"""Hybrid search (SPEC D2): vector top K + keyword top K -> RRF (k=60) -> top N."""

import asyncio
import uuid
from dataclasses import dataclass

import pytest

from app.services.authentication.permissions import Viewer
from app.services.rag.retrieval.search import SearchResult, _vector_search, hybrid_search, rrf_merge
from tests.factories import make_workspace
from tests.search_helpers import EMBEDDER, make_doc_with_chunks


@dataclass
class C:  # a stand-in chunk for the pure RRF tests
    id: str


def vec(*ids):
    return [(C(i), "doc", 0.5) for i in ids]


def kw(*ids):
    return [(C(i), "doc") for i in ids]


def test_rrf_uses_one_over_k_plus_rank():
    (hit,) = rrf_merge(vec("a"), [], k=60, top_n=8)
    assert hit.score == pytest.approx(1 / 61)
    assert (hit.vector_rank, hit.keyword_rank) == (1, None)


def test_rrf_adds_scores_from_both_lists():
    hits = rrf_merge(vec("a", "b"), kw("b", "c"), k=60, top_n=8)
    assert [h.chunk.id for h in hits] == ["b", "a", "c"]
    assert hits[0].score == pytest.approx(1 / 62 + 1 / 61)
    assert (hits[0].vector_rank, hits[0].keyword_rank) == (2, 1)
    assert hits[2].similarity is None  # keyword-only hit


def test_rrf_keeps_top_n_only():
    hits = rrf_merge(vec(*"abcdefghij"), [], k=60, top_n=8)
    assert [h.chunk.id for h in hits] == list("abcdefgh")


def test_rrf_without_top_n_keeps_everything():
    hits = rrf_merge(vec(*"abcdefghij"), [], k=60, top_n=None)
    assert [h.chunk.id for h in hits] == list("abcdefghij")


def test_rrf_ties_prefer_the_vector_list():
    hits = rrf_merge(vec("v"), kw("k"), k=60, top_n=8)
    assert [h.chunk.id for h in hits] == ["v", "k"]


def test_rrf_k_changes_the_weight_of_top_ranks():
    small_k = rrf_merge(vec("a", "b"), kw("b"), k=1, top_n=8)
    assert [h.chunk.id for h in small_k] == ["b", "a"]


@pytest.mark.parametrize(
    ("hits", "keyword", "best", "weak"),
    [
        ([], 0, None, True),
        (["x"], 1, 0.1, False),  # a keyword match is enough
        (["x"], 0, 0.9, False),  # a close vector match is enough
        (["x"], 0, 0.2, True),
        (["x"], 0, None, True),
    ],
)
def test_weak_search(hits, keyword, best, weak):
    result = SearchResult(
        hits=hits, vector_count=len(hits), keyword_count=keyword, best_similarity=best
    )
    assert result.is_weak(0.45) is weak


# --- against the database ------------------------------------------------------------------

EXAM = "The DBMS end semester exam is on 12 November 2025 in hall B."
FEES = "Hostel fee refund requests must reach the accounts office within 30 days."
LIBRARY = "The library is open from 8 am to 10 pm on working days."


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [EXAM, FEES], title="Exam rules")
    await make_doc_with_chunks(db_session, workspace, [LIBRARY], title="Library guide")
    return workspace


async def search(session, settings, ws, question, *, role="member", use_vector=True, **kw):
    vector = EMBEDDER.vector(question) if use_vector else None
    viewer = Viewer(workspace_id=ws.id, role=role)
    return await hybrid_search(session, viewer, question, vector, settings=settings, **kw)


async def test_finds_the_chunk_by_meaning_and_keywords(db_session, settings, ws):
    result = await search(db_session, settings, ws, "When is the DBMS exam?")
    assert result.hits[0].chunk.content == EXAM
    top = result.hits[0]
    assert top.vector_rank == 1 and top.keyword_rank == 1
    assert top.document.title == "Exam rules"
    assert result.keyword_count == 1
    assert 0 < result.best_similarity <= 1


async def test_keyword_search_uses_websearch_syntax(db_session, settings, ws):
    quoted = await search(db_session, settings, ws, '"refund requests"', use_vector=False)
    assert [h.chunk.content for h in quoted.hits] == [FEES]
    either = await search(db_session, settings, ws, "library or hostel", use_vector=False)
    assert {h.chunk.content for h in either.hits} == {FEES, LIBRARY}
    excluded = await search(db_session, settings, ws, "library -hall", use_vector=False)
    assert [h.chunk.content for h in excluded.hits] == [LIBRARY]


async def test_keyword_only_when_there_is_no_vector(db_session, settings, ws):
    result = await search(db_session, settings, ws, "library working days", use_vector=False)
    assert result.vector_count == 0 and result.best_similarity is None
    assert [h.chunk.content for h in result.hits] == [LIBRARY]


async def test_odd_input_does_not_break_the_keyword_query(db_session, settings, ws):
    for question in ['"unclosed', "a & b | !c", "'; DROP TABLE chunks; --", "(((", ""]:
        result = await search(db_session, settings, ws, question)
        assert isinstance(result.hits, list)


async def test_limits_come_from_settings(db_session, settings):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(
        db_session, workspace, [f"Exam rule number {i} for the DBMS exam." for i in range(12)]
    )
    full = await search(db_session, settings, workspace, "DBMS exam rule")
    assert len(full.hits) == 8  # top 8
    assert len(full.candidates) == 12  # every fused hit, for the per-document cap
    assert full.hits == full.candidates[:8]
    small = settings.model_copy(update={"SEARCH_VECTOR_TOP_K": 3, "SEARCH_KEYWORD_TOP_K": 2})
    limited = await search(db_session, small, workspace, "DBMS exam rule")
    assert (limited.vector_count, limited.keyword_count) == (3, 2)
    assert len(limited.hits) <= 5


async def test_chunks_without_embeddings_are_found_by_keywords_only(db_session, settings):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [EXAM], embed=False)
    result = await search(db_session, settings, workspace, "DBMS exam")
    assert result.vector_count == 0 and result.keyword_count == 1


async def test_unrelated_question_is_weak(db_session, settings, ws):
    result = await search(db_session, settings, ws, "Who won the cricket world cup?")
    assert result.keyword_count == 0
    assert result.is_weak(settings.SEARCH_MIN_SIMILARITY)


async def test_staff_preview_adds_drafts_members_cannot(db_session, settings, ws):
    await make_doc_with_chunks(
        db_session, ws, ["Draft rule: the DBMS viva is on 20 November."], status="draft"
    )
    staff = await search(db_session, settings, ws, "DBMS viva", role="staff", preview_drafts=True)
    assert any("viva" in h.chunk.content for h in staff.hits)
    staff_plain = await search(db_session, settings, ws, "DBMS viva", role="staff")
    member = await search(db_session, settings, ws, "DBMS viva", preview_drafts=True)
    for result in (staff_plain, member):
        assert not any("viva" in h.chunk.content for h in result.hits)


async def test_another_workspace_is_never_searched(db_session, settings, ws):
    other = await make_workspace(db_session)
    result = await search(db_session, settings, other, "When is the DBMS exam?")
    assert result.hits == []
    assert result.is_weak(0.0)
    assert uuid.UUID(str(other.id)) != ws.id


async def test_keyword_search_needs_every_word(db_session, settings, ws):
    """websearch_to_tsquery joins words with AND: one missing word means no keyword hit
    (without the OR fallback of SPEC D5, see test_search_fallback.py)."""
    no_fallback = settings.model_copy(update={"SEARCH_OR_FALLBACK": False})
    result = await search(db_session, no_fallback, ws, "library hours", use_vector=False)
    assert result.hits == []


async def test_the_vector_search_can_use_the_hnsw_index(db_session):
    # 9C2 SE4: ORDER BY distance, id forced a full scan + sort even with seq scans off
    from sqlalchemy import text

    from app.services.authentication.permissions import Viewer
    from app.services.rag.retrieval.search import vector_query
    from tests.factories import make_workspace
    from tests.search_helpers import EMBEDDER

    ws = await make_workspace(db_session)
    query = vector_query(
        Viewer(workspace_id=ws.id, role="member"), EMBEDDER.vector("exam"), 40, False
    )
    compiled = query.compile(
        dialect=db_session.bind.dialect, compile_kwargs={"literal_binds": True}
    )
    # An almost empty test table: tell the planner to avoid a sort when it can (the index
    # gives the order). With the old tie-breaker no index could give it.
    for setting in ("enable_seqscan", "enable_sort", "enable_bitmapscan"):
        await db_session.execute(text(f"SET LOCAL {setting} = off"))
    plan = "\n".join(
        row[0] for row in (await db_session.execute(text(f"EXPLAIN {compiled}"))).all()
    )
    assert "ix_chunks_embedding_hnsw" in plan, plan


async def test_a_stop_during_the_search_stays_a_stop():
    """D101: the student pressed Stop while the database searched. The closed connection must
    not turn the stop into a database error (it was then saved as a crash)."""

    class Closed:
        stopped = False

        async def scalar(self, *a):
            return 5  # a small workspace: the exact scan

        async def execute(self, statement, *a):
            if self.stopped:
                raise RuntimeError("Can't reconnect until invalid transaction is rolled back")
            if "cosine" in str(statement) or "<=>" in str(statement):
                self.stopped = True
                raise asyncio.CancelledError

    viewer = Viewer(workspace_id=uuid.uuid4(), role="member")
    with pytest.raises(asyncio.CancelledError):
        await _vector_search(
            Closed(), viewer, [0.0] * 1024, limit=5, ef_search=40, preview_drafts=False
        )
