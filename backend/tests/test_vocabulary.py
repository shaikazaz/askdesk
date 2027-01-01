"""SPEC D7: typo matching against a vocabulary of what members may see (pg_trgm)."""

import uuid

import pytest
from sqlalchemy import select

from app.models import SearchTerm
from app.rebuild_vocabulary import _main as rebuild_main
from app.services.authentication.permissions import Viewer
from app.services.documents import publishing
from app.services.rag.query.vocabulary import correct_typos, refresh_vocabulary
from app.services.rag.retrieval.retrieve import retrieve
from app.services.rag.retrieval.search import SearchHit, SearchResult, merge_results
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_document, make_workspace
from tests.search_helpers import DAY, EMBEDDER, add_chunk, make_doc_with_chunks

LIBRARY = "The central library is open until 8 pm. A late return costs a fine per book."
HOLIDAY = "The college is closed on 28 October 2026: a holiday because of the cyclone."


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [LIBRARY, HOLIDAY], title="Notices")
    await make_doc_with_chunks(
        db_session, workspace, ["Secret draft about the zygomorphic project."], status="draft"
    )
    await make_doc_with_chunks(
        db_session, workspace, ["Staff only: the quarantine register."], visibility="staff"
    )
    await refresh_vocabulary(db_session, workspace.id)
    return workspace


async def words(session, workspace_id) -> set[str]:
    rows = await session.execute(
        select(SearchTerm.term).where(SearchTerm.workspace_id == workspace_id)
    )
    return set(rows.scalars())


async def fix(session, ws, question, **kw):
    return await correct_typos(session, ws.id, question, **kw)


async def test_vocabulary_has_only_what_members_may_see(db_session, ws):
    vocabulary = await words(db_session, ws.id)
    assert {"library", "cyclone", "holiday", "notices"} <= vocabulary  # title words too
    assert "zygomorphic" not in vocabulary  # draft (SPEC D1)
    assert "quarantine" not in vocabulary  # staff-only
    assert not any(len(w) < 3 for w in vocabulary)


async def test_common_typos_are_corrected(db_session, ws):
    result = await fix(db_session, ws, "libary closing time, why was 28 oct a holyday?")
    assert result.text == "library closing time, why was 28 oct a holiday?"
    assert result.corrections == {"libary": "library", "holyday": "holiday"}


async def test_the_first_capital_is_kept(db_session, ws):
    assert (await fix(db_session, ws, "Libary hours")).text == "Library hours"


@pytest.mark.parametrize(
    "question",
    [
        "is there class tomorrow",  # English stop word missing from the vocabulary
        "late returns of books",  # another form of a known word (same stem)
        "best phone",  # short words are never corrected
        "who won the cricket world cup",  # "cricket" is not "ticket"
        "chutti kab hai",  # Hinglish
        "kyclone",  # typos rarely change the first letter
        "zygomorphic",  # never corrected TO a draft-only word (and not in vocabulary)
    ],
)
async def test_real_words_are_left_alone(db_session, ws, question):
    result = await fix(db_session, ws, question)
    assert result.text == question and result.corrections == {}


async def test_draft_and_staff_words_are_never_suggested(db_session, ws):
    # one edit away from the draft word and the staff-only word
    result = await fix(db_session, ws, "zygomorphik quarantinee")
    assert result.corrections == {}


async def test_known_words_are_not_corrected(db_session, ws):
    result = await fix(db_session, ws, "libary", known={"LIBARY"})
    assert result.corrections == {}


async def test_another_workspace_vocabulary_is_not_used(db_session, ws):
    other = await make_workspace(db_session)
    assert (await fix(db_session, other, "libary")).corrections == {}


async def test_refresh_replaces_old_words(db_session, ws):
    doc = await make_doc_with_chunks(db_session, ws, ["Convocation ceremony in December."])
    await refresh_vocabulary(db_session, ws.id)
    assert "convocation" in await words(db_session, ws.id)
    doc.status = "unpublished"
    await db_session.flush()
    await refresh_vocabulary(db_session, ws.id)
    assert "convocation" not in await words(db_session, ws.id)


async def test_publishing_refreshes_the_vocabulary(db_session, ws):
    draft = await make_document(db_session, ws, title="Exam notice", status="draft", doc_date=DAY)
    await add_chunk(db_session, draft, "The supplementary examination fee is 750 rupees.")
    assert "supplementary" not in await words(db_session, ws.id)
    await publishing.publish(
        db_session,
        workspace_id=ws.id,
        actor_user_id=None,
        document_id=draft.id,
        version_group_id=draft.version_group_id,
    )
    assert "supplementary" in await words(db_session, ws.id)
    fixed = await fix(db_session, ws, "suplementary fee")
    assert fixed.text == "supplementary fee"


async def test_unpublish_delete_and_visibility_refresh_the_vocabulary(
    db_client, db_session, settings, ws
):
    user = await make_active_user(db_session, ws, role="staff")
    client = await log_in(db_client, db_session, settings, user)
    a = await make_doc_with_chunks(db_session, ws, ["Hackathon registration closes soon."])
    b = await make_doc_with_chunks(db_session, ws, ["Scholarship forms are at the office."])
    c = await make_doc_with_chunks(db_session, ws, ["Internship letters need a signature."])
    await refresh_vocabulary(db_session, ws.id)
    assert {"hackathon", "scholarship", "internship"} <= await words(db_session, ws.id)

    r = await client.post(f"/documents/{a.id}/unpublish", headers=csrf(client))
    assert r.status_code == 200
    r = await client.delete(f"/documents/{b.id}", headers=csrf(client))
    assert r.status_code == 204
    r = await client.patch(f"/documents/{c.id}", json={"visibility": "staff"}, headers=csrf(client))
    assert r.status_code == 200
    remaining = await words(db_session, ws.id)
    assert not {"hackathon", "scholarship", "internship"} & remaining
    assert "library" in remaining


async def test_retrieve_also_searches_the_corrected_question(db_session, settings, ws):
    viewer = Viewer(workspace_id=ws.id, role="member")
    found = await retrieve(db_session, viewer, "libary fine", settings=settings, embedder=EMBEDDER)
    assert found.queries == ["libary fine", "library fine"]
    assert found.corrections == {"libary": "library"}
    assert found.result.hits[0].chunk.content == LIBRARY
    assert not found.weak

    off = settings.model_copy(update={"TYPO_CORRECTION": False})
    plain = await retrieve(db_session, viewer, "libary fine", settings=off, embedder=EMBEDDER)
    assert plain.queries == ["libary fine"] and plain.corrections == {}


def _hit(chunk_id, score=0.0, similarity=None):
    class C:
        id = chunk_id

    return SearchHit(C(), None, score, None, None, similarity)  # type: ignore[arg-type]


def test_merge_results_fuses_several_searches():
    a = SearchResult(
        hits=[], vector_count=2, keyword_count=0, best_similarity=0.4, keyword_mode=None,
        candidates=[_hit("x", similarity=0.4), _hit("y", similarity=0.3)],
    )  # fmt: skip
    b = SearchResult(
        hits=[], vector_count=2, keyword_count=1, best_similarity=0.7, keyword_mode="all",
        candidates=[_hit("y", similarity=0.7), _hit("z")],
    )  # fmt: skip
    merged = merge_results([a, b], k=60, top_n=2)
    assert [h.chunk.id for h in merged.candidates] == ["y", "x", "z"]  # y is in both lists
    assert merged.candidates[0].similarity == 0.7  # best similarity kept
    assert [h.chunk.id for h in merged.hits] == ["y", "x"]
    assert (merged.keyword_count, merged.keyword_mode, merged.best_similarity) == (1, "all", 0.7)
    assert merge_results([a], k=60, top_n=8) is a


async def test_rebuild_command_refuses_an_unknown_workspace(capsys):
    assert await rebuild_main(f"no-such-{uuid.uuid4().hex[:6]}") == 1
    assert "no workspace" in capsys.readouterr().out
