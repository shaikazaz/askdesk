"""Failure handling (SPEC E6): retries -> fallback provider -> friendly message, and approved
verified answers are still served while every provider is down."""

import datetime as dt

import pytest

from app.models import VerifiedAnswerSource
from app.providers.fakes import FakeLLM
from app.services.authentication.permissions import Viewer
from app.services.rag.generation.answer_record import LLM_DOWN_MESSAGE
from app.services.rag.retrieval.verified import find_verified_answer
from tests.ask_helpers import ask, last, use_llms
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_document, make_workspace
from tests.search_helpers import EMBEDDER, add_verified, make_doc_with_chunks, matching_off

EXAM = "The DBMS end semester exam is on 12 November 2025 in hall B."
Q = "When is the DBMS exam?"
DAY = dt.date(2025, 1, 1)


def all_down(app):
    use_llms(
        app,
        FakeLLM(provider="ollama", fail_times=99),
        FakeLLM(provider="groq", fail_times=99),
        retries=1,
    )


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [EXAM])
    await matching_off(db_session, workspace)  # test the E5/E6 path, not F3 matching
    return workspace


async def as_role(client, session, settings, ws, role="member"):
    await log_in(client, session, settings, await make_active_user(session, ws, role=role))


async def test_outage_with_matching_off_serves_no_verified_answer(
    app, db_client, db_session, settings, ws
):
    # 9C2 TR2: turning verified matching off must stop EVERY path that serves them
    await add_verified(db_session, ws)
    await as_role(db_client, db_session, settings, ws)
    all_down(app)
    _, events = await ask(db_client, Q)
    assert last(events)["answer_type"] == "error"
    assert last(events)["code"] == "llm_unavailable"


async def test_with_matching_on_an_outage_does_not_stop_a_verified_answer(
    app, db_client, db_session, settings, ws
):
    from sqlalchemy import update

    from app.models import FeatureFlag

    va = await add_verified(db_session, ws)
    await db_session.execute(
        update(FeatureFlag).where(FeatureFlag.workspace_id == ws.id).values(enabled=True)
    )
    await as_role(db_client, db_session, settings, ws)
    all_down(app)
    _, events = await ask(db_client, Q)
    assert last(events)["answer_type"] == "verified"
    assert last(events)["verified"]["id"] == str(va.id)


async def test_outage_without_a_match_gives_the_friendly_message(
    app, db_client, db_session, settings, ws
):
    await add_verified(db_session, ws, question="How do I pay the hostel fee?")
    await as_role(db_client, db_session, settings, ws)
    all_down(app)
    _, events = await ask(db_client, Q)
    assert last(events)["code"] == "llm_unavailable"
    assert last(events)["message"] == LLM_DOWN_MESSAGE


@pytest.mark.parametrize("status", ["proposed", "needs_review", "rejected", "archived"])
async def test_only_approved_answers_are_served(app, db_client, db_session, settings, ws, status):
    await add_verified(db_session, ws, status=status)
    await as_role(db_client, db_session, settings, ws)
    all_down(app)
    _, events = await ask(db_client, Q)
    assert last(events)["code"] == "llm_unavailable"


async def test_verified_answers_of_another_workspace_are_never_served(
    app, db_client, db_session, settings, ws
):
    await add_verified(db_session, await make_workspace(db_session))
    await as_role(db_client, db_session, settings, ws)
    all_down(app)
    _, events = await ask(db_client, Q)
    assert last(events)["code"] == "llm_unavailable"


# --- the lookup and the permission filter (D1) ---------------------------------------------


async def link(session, va, doc):
    session.add(
        VerifiedAnswerSource(
            workspace_id=va.workspace_id, verified_answer_id=va.id, document_id=doc.id
        )
    )
    await session.flush()


async def lookup(session, ws, role="member", question=Q, min_similarity=0.92):
    viewer = Viewer(workspace_id=ws.id, role=role)
    return await find_verified_answer(
        session, viewer, EMBEDDER.vector(question), min_similarity=min_similarity
    )


async def test_answer_with_a_staff_only_source_is_hidden_from_members(db_session, ws):
    va = await add_verified(db_session, ws, source=None)
    staff_doc = await make_document(
        db_session, ws, status="published", visibility="staff", doc_date=DAY
    )
    await link(db_session, va, staff_doc)
    assert await lookup(db_session, ws) is None
    assert (await lookup(db_session, ws, role="staff")).id == va.id


async def test_answer_with_visible_sources_is_served(db_session, ws):
    va = await add_verified(db_session, ws, source=None)
    await link(
        db_session, va, await make_document(db_session, ws, status="published", doc_date=DAY)
    )
    match = await lookup(db_session, ws)
    assert match.id == va.id and match.similarity == pytest.approx(1.0)


async def test_a_knowledge_gap_is_never_served(db_session, ws):
    # Changed in Prompt 7 (SPEC F2): a gap is a question the documents can't answer.
    await add_verified(db_session, ws, is_knowledge_gap=True)
    assert await lookup(db_session, ws) is None


async def test_an_answer_with_no_source_left_is_not_served(db_session, ws):
    await add_verified(db_session, ws, source=None)
    assert await lookup(db_session, ws) is None


async def test_only_close_questions_match(db_session, ws):
    await add_verified(db_session, ws)
    assert await lookup(db_session, ws, question="How do I pay the hostel fee?") is None
    assert await lookup(db_session, ws, min_similarity=0.0) is not None


async def test_no_vector_means_no_match(db_session, ws):
    await add_verified(db_session, ws)
    viewer = Viewer(workspace_id=ws.id, role="member")
    assert await find_verified_answer(db_session, viewer, None, min_similarity=0.5) is None
