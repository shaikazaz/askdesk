"""D80: POST /debug/ask shows staff every step of an answer; students never see it."""

import pytest
from sqlalchemy import func, select

from app.models import Conversation, Message
from app.services.answer import CHECK_REMOVED_MESSAGE, NOT_FOUND_MESSAGE
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

EXAM = "Regular exams: 04.01.2027 (Monday) to 19.01.2027 (Tuesday)."
QUESTION = "Regular exams Monday to Tuesday: how many days?"


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [EXAM], title="Circular 34 - Exam dates")
    await make_doc_with_chunks(
        db_session, workspace, ["Regular exams staff duty list."], title="Duty", visibility="staff"
    )
    return workspace


async def debug(client, question=QUESTION, **extra):
    return await client.post(
        "/debug/ask", json={"question": question, **extra}, headers=csrf(client)
    )


async def as_role(role, db_client, db_session, settings, ws):
    user = await make_active_user(db_session, ws, role=role, two_factor=role != "member")
    await log_in(db_client, db_session, settings, user)


async def test_staff_see_every_step_and_nothing_is_saved(app, db_client, db_session, settings, ws):
    await as_role("staff", db_client, db_session, settings, ws)
    raw = "They are 04.01.2027 to 19.01.2027, 16 days [S1]. The fee is 500 [S1]."
    use_llm(app, raw)
    out = (await debug(db_client)).json()
    assert out["raw_answer"] == raw
    assert out["answer"] == "They are 04.01.2027 to 19.01.2027, 16 days [S1]."
    assert out["dropped"] == [
        {"text": "The fee is 500 [S1].", "reason": "not_in_source", "numbers": [500]}
        | {"kept_part": None}
    ]
    assert any('write "16 calendar days"' in n for n in out["notes"])
    assert out["queries"][0] == QUESTION and out["rerank"] is False
    assert EXAM in out["context"] and out["prompt"][0]["role"] == "system"
    hit = out["hits"][0]
    assert hit["source"] == 1 and hit["page"] == 1 and hit["similarity"] is not None
    for table in (Conversation, Message):
        assert await db_session.scalar(select(func.count()).select_from(table)) == 0


async def test_it_searches_as_a_student_unless_told_otherwise(
    app, db_client, db_session, settings, ws
):
    await as_role("staff", db_client, db_session, settings, ws)
    use_llm(app, "NOT_FOUND")
    titles = {h["title"] for h in (await debug(db_client)).json()["hits"]}
    assert titles == {"Circular 34 - Exam dates"}
    titles = {h["title"] for h in (await debug(db_client, as_student=False)).json()["hits"]}
    assert "Duty" in titles


async def test_the_reason_for_not_found(app, db_client, db_session, settings, ws):
    await as_role("staff", db_client, db_session, settings, ws)
    use_llm(app, "NOT_FOUND")
    out = (await debug(db_client)).json()
    assert (out["answer_type"], out["not_found_reason"]) == ("not_found", "model_not_found")
    assert out["answer"].startswith(NOT_FOUND_MESSAGE)
    use_llm(app, "They take 99 days [S1].")
    out = (await debug(db_client)).json()
    assert (out["not_found_reason"], out["answer"]) == ("check_removed", CHECK_REMOVED_MESSAGE)
    use_llm(app, "They are in January.")
    assert (await debug(db_client)).json()["not_found_reason"] == "no_citation"


async def test_members_never_get_it(app, db_client, db_session, settings, ws):
    await as_role("member", db_client, db_session, settings, ws)
    use_llm(app, "They are 04.01.2027 to 19.01.2027 [S1].")
    assert (await debug(db_client)).status_code == 403
    _, events = await ask(db_client, QUESTION)
    assert not {"prompt", "context", "raw_answer", "hits", "dropped"} & set(last(events))


async def test_off_in_production_unless_switched_on(
    app, db_client, db_session, settings, ws, monkeypatch
):
    await as_role("staff", db_client, db_session, settings, ws)
    use_llm(app, "NOT_FOUND")
    monkeypatch.setattr(settings, "ENV", "production")
    assert (await debug(db_client)).status_code == 404
    monkeypatch.setattr(settings, "RAG_DEBUG", True)
    assert (await debug(db_client)).status_code == 200
