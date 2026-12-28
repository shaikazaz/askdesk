"""9F Part 2: the questions of the browser journeys (e2e/journeys.spec.ts), asked here against
the REAL demo documents (all 13, incl. the scanned bus notice) with the fake embedder and the
e2e stack's search setting, so a journey failure in CI can't come from the documents."""

import os
from pathlib import Path

import pytest

from app.providers.fakes import FakeEmbedder
from app.seed_demo import run_seed_demo
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace

_UP = Path(__file__).resolve().parents
REPO_DEMO_DOCS = _UP[2] / "database" / "seeds" / "demo_docs"  # CI: the checkout
DEMO_DOCS = Path(os.environ.get("DEMO_DOCS_DIR", "/demo_docs"))
if not (DEMO_DOCS / "demo_docs.json").exists():
    DEMO_DOCS = REPO_DEMO_DOCS

pytestmark = pytest.mark.skipif(
    not (DEMO_DOCS / "demo_docs.json").exists(), reason="the demo PDFs are not mounted here"
)


@pytest.fixture
async def college(app, db_session, settings, tmp_path):
    from app.services.documents.storage import DiskStorage

    # like docker-compose.yml's e2e api: fake embeddings have low similarities
    app.state.settings = app.state.settings.model_copy(update={"SEARCH_MIN_SIMILARITY": 0.05})
    ws = await make_workspace(db_session, slug="journeys")
    await run_seed_demo(
        db_session,
        folder=DEMO_DOCS,
        workspace_slug=ws.slug,
        storage=DiskStorage(tmp_path / "uploads"),
        embedder=FakeEmbedder(dim=settings.EMBED_DIM),
        settings=settings,
        require_demo=False,
    )
    return ws


async def _student(db_client, db_session, settings, ws, profile):
    user = await make_active_user(db_session, ws)
    user.profile = profile
    await db_session.flush()
    await log_in(db_client, db_session, settings, user)


async def test_a_student_without_a_branch_is_asked_which_one(
    app, db_client, db_session, settings, college
):
    await _student(db_client, db_session, settings, college, {"asked": True})
    llm = use_llm(app, "The lab exams start on 21 December [S1].")
    _, events = await ask(db_client, "When are the laboratory end examinations?")
    done = last(events)
    assert done["answer_type"] == "clarify", done["content"]
    assert done["content"].startswith(
        "Which branch are you in? The documents give different rules for"
    )
    assert "ECE and ME" in done["content"] or "ME and ECE" in done["content"]
    assert llm.calls == []


async def test_an_ece_student_gets_the_ece_circular_first(
    app, db_client, db_session, settings, college
):
    await _student(
        db_client, db_session, settings, college, {"asked": True, "programme": "ECE", "year": 2}
    )
    use_llm(app, "This is a fake answer [S1].")
    _, events = await ask(db_client, "When are the laboratory end examinations?")
    done = last(events)
    assert done["answer_type"] == "answer", done["content"]
    assert done["citations"][0]["title"] == "Laboratory End Examinations - B.Tech ECE"
    assert "Source 1 is for ECE students." in done["content"]


async def test_the_other_journey_questions(app, db_client, db_session, settings, college):
    await _student(
        db_client, db_session, settings, college, {"asked": True, "programme": "ECE", "year": 2}
    )
    use_llm(app)  # the default answer, as in the browser tests
    cases = {
        "What time should I reach the examination hall?": {"answer"},
        "kal college hai?": {"answer", "clarify", "not_found"},
        "40 classes held, how many can I miss?": {"verified"},
        "meri attendance?": {"personal"},
    }
    conversation = {}  # one chat, like the browser journey (follow-ups are rewritten, D3)
    for question, types in cases.items():
        _, events = await ask(db_client, question, **conversation)
        assert last(events)["answer_type"] in types, (question, last(events))
        conversation = {"conversation_id": last(events)["conversation_id"]}
    # words in hash slots no demo text uses (e2e/journeys.spec.ts NOT_FOUND has the same)
    _, events = await ask(db_client, "tiger koala?")
    assert last(events)["answer_type"] == "not_found"
