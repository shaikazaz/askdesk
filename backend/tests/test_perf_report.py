"""9E E6: real numbers without extra AI calls: time to the first visible text is saved with every
answer, and scripts/perf_report.py turns the messages table into a markdown report (counts and
times only, never question or answer text)."""

import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from app.models import Conversation, Message
from scripts.perf_report import report
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

EXAM = "The DBMS end semester exam is on 12 November 2025 in hall B."
ANSWER = "The DBMS exam is on 12 November 2025 [S1]."


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [EXAM], title="Exam rules")
    return workspace


async def test_the_first_token_time_is_saved(app, db_client, db_session, settings, ws):
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    use_llm(app, ANSWER)
    _, events = await ask(db_client, "When is the DBMS exam?")
    message = await db_session.scalar(
        select(Message)
        .where(Message.id == uuid.UUID(last(events)["message_id"]))
        .execution_options(populate_existing=True)
    )
    assert message.first_token_ms is not None
    assert 0 <= message.first_token_ms <= message.latency_ms


async def test_an_answer_shown_at_once_has_first_token_equal_to_latency(
    app, db_client, db_session, settings, ws
):
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    use_llm(app, ANSWER)
    _, events = await ask(db_client, "What is my attendance?")  # a fixed reply, no stream
    message = await db_session.get(Message, uuid.UUID(last(events)["message_id"]))
    assert message.first_token_ms == message.latency_ms


async def _answers(session, ws, user, rows):
    conv = Conversation(workspace_id=ws.id, user_id=user.id)
    session.add(conv)
    await session.flush()
    for i, (provider, kind, latency, first, day) in enumerate(rows):
        session.add(
            Message(
                workspace_id=ws.id,
                conversation_id=conv.id,
                role="assistant",
                content=f"secret answer text {i}",
                answer_type=kind,
                provider=provider,
                model="m",
                latency_ms=latency,
                first_token_ms=first,
                created_at=dt.datetime(2026, 12, day, 6, 0, tzinfo=dt.UTC),
            )
        )
    await session.flush()


async def test_the_report_has_percentiles_rates_and_no_text(db_session):
    ws = await make_workspace(db_session)
    user = await make_active_user(db_session, ws)
    rows = [("groq", "answer", ms, ms // 4, 16) for ms in (1000, 2000, 3000, 4000)]
    rows += [("groq", "not_found", 500, 500, 17), (None, "verified", 40, 40, 17)]
    await _answers(db_session, ws, user, rows)
    text = await report(db_session, workspace_slug=ws.slug, since=dt.date(2026, 12, 1))
    assert "| groq | m | answer | 4 | 2500 | 3850 | 625 | 962 |" in text  # p50 / p95 interpolated
    assert "| 2026-12-16 | 4 |" in text and "| 2026-12-17 | 2 |" in text
    assert "Not found: 1 of 6 (16.7%)" in text
    assert "Verified answers: 1 of 6 (16.7%)" in text
    assert "secret" not in text


async def test_an_empty_period_says_so(db_session):
    ws = await make_workspace(db_session)
    text = await report(db_session, workspace_slug=ws.slug, since=dt.date(2026, 12, 1))
    assert "No answers in this period." in text
