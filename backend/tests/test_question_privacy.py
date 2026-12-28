"""SPEC I4, B7 (9C P1): personal data in a QUESTION is masked before it leaves the server
(LLM prompt, follow-up rewrite history) and before it is stored (messages, conversation title)."""

import uuid

import pytest
from sqlalchemy import select

from app.models import Conversation, Message
from app.services.rag.query.rewrite import Turn, format_history
from tests.ask_helpers import all_prompt_text, ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

ATTENDANCE = (
    "Min attendance: students need 75 percent attendance in every course to write the exam."
)
ROLL = r"AP\d{7}"
PHONE = "9876543210"


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session, name="CSE", settings={"roll_number_pattern": ROLL})
    await make_doc_with_chunks(db_session, workspace, [ATTENDANCE], title="Attendance policy")
    return workspace


@pytest.fixture
async def member(db_client, db_session, settings, ws):
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    return user


async def _saved(session, conversation_id: str) -> list[Message]:
    rows = await session.execute(
        select(Message)
        .where(Message.conversation_id == uuid.UUID(conversation_id))
        .order_by(Message.created_at)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def test_roll_number_is_masked_but_the_answer_still_finds_the_policy(
    app, db_client, db_session, member
):
    llm = use_llm(app, "Minimum attendance is 75 percent [S1].")
    _, events = await ask(db_client, "my roll no AP2211003, min attendance?")
    done = last(events)
    assert done["answer_type"] == "answer"  # retrieval still found the attendance policy
    assert done["citations"][0]["title"] == "Attendance policy"
    prompt = all_prompt_text(llm)
    assert "AP2211003" not in prompt
    assert "AP*****03" in prompt  # the B7 warning shape
    saved = await _saved(db_session, done["conversation_id"])
    assert saved[0].role == "user" and saved[0].content == "my roll no AP*****03, min attendance?"
    conversation = await db_session.get(Conversation, uuid.UUID(done["conversation_id"]))
    assert "AP2211003" not in conversation.title


async def test_phone_and_email_never_reach_the_llm_or_the_database(
    app, db_client, db_session, member
):
    llm = use_llm(app, "Minimum attendance is 75 percent [S1].")
    _, events = await ask(db_client, f"call {PHONE} or mail ravi.k@gmail.com: min attendance?")
    done = last(events)
    prompt = all_prompt_text(llm)
    assert PHONE not in prompt and "ravi.k@gmail.com" not in prompt
    saved = await _saved(db_session, done["conversation_id"])
    assert PHONE not in saved[0].content and "ravi.k@gmail.com" not in saved[0].content
    assert "98******10" in saved[0].content


async def test_follow_up_history_sent_to_the_llm_is_masked(app, db_client, db_session, member):
    llm = use_llm(
        app,
        "Minimum attendance is 75 percent [S1].",
        "What is the minimum attendance?",  # the follow-up rewrite
        "Minimum attendance is 75 percent [S1].",
    )
    _, events = await ask(db_client, "roll AP2211003: min attendance?")
    conversation_id = last(events)["conversation_id"]
    # An older row stored before masking existed still must not leave the server unmasked.
    old = Message(
        workspace_id=member.workspace_id,
        conversation_id=uuid.UUID(conversation_id),
        role="user",
        content=f"my phone is {PHONE}",
    )
    db_session.add(old)
    await db_session.commit()
    await ask(db_client, "and for labs?", conversation_id=conversation_id)
    rewrite_prompt = "\n".join(m["content"] for m in llm.calls[1])
    assert "AP2211003" not in rewrite_prompt and PHONE not in rewrite_prompt


def test_format_history_masks_phone_and_email_even_without_a_roll_pattern():
    text = format_history([Turn("user", f"I am a***? no: {PHONE}, x.y@student.example.edu")], 6)
    assert PHONE not in text and "x.y@student.example.edu" not in text
