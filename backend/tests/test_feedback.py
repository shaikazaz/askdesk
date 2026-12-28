"""Feedback (SPEC G1): thumbs up/down on your own answers, a reason for a thumbs-down, one
vote per user and answer (can change it), escalation offered after a thumbs-down."""

import uuid

import pytest
from sqlalchemy import func, select

from app.models import Escalation, Feedback, Message
from tests.auth_helpers import csrf, log_in, make_active_user, make_guest
from tests.factories import make_answer, make_workspace


@pytest.fixture
async def world(db_session, settings):
    ws = await make_workspace(db_session)
    other_ws = await make_workspace(db_session)
    demo = await make_workspace(db_session, slug=settings.DEMO_WORKSPACE_SLUG, is_demo=True)
    member = await make_active_user(db_session, ws)
    classmate = await make_active_user(db_session, ws)
    stranger = await make_active_user(db_session, other_ws)
    guest = await make_guest(db_session, demo)
    other_guest = await make_guest(db_session, demo)
    return {
        "member": member,
        "classmate": classmate,
        "stranger": stranger,
        "guest": guest,
        "answer": await make_answer(db_session, ws, member),
        "classmate_answer": await make_answer(db_session, ws, classmate),
        "guest_answer": await make_answer(db_session, demo, guest),
        "other_guest_answer": await make_answer(db_session, demo, other_guest),
    }


async def vote(client, message_id, **body):
    return await client.put(f"/messages/{message_id}/feedback", json=body, headers=csrf(client))


async def as_user(db_client, db_session, settings, user):
    await log_in(db_client, db_session, settings, user)
    return db_client


async def test_thumbs_up_is_saved(db_client, db_session, settings, world):
    client = await as_user(db_client, db_session, settings, world["member"])
    response = await vote(client, world["answer"].id, rating="up")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rating"] == "up" and body["reason"] is None
    assert body["offer_escalation"] is False
    saved = await db_session.scalar(
        select(Feedback).where(Feedback.message_id == world["answer"].id)
    )
    assert saved.rating == "up" and saved.user_id == world["member"].id


async def test_thumbs_down_needs_a_reason_and_offers_escalation(
    db_client, db_session, settings, world
):
    client = await as_user(db_client, db_session, settings, world["member"])
    assert (await vote(client, world["answer"].id, rating="down")).status_code == 422
    response = await vote(
        client, world["answer"].id, rating="down", reason="other", comment="  It is old  "
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["reason"], body["comment"]) == ("other", "It is old")
    assert body["offer_escalation"] is True


@pytest.mark.parametrize(
    "body",
    [
        {"rating": "up", "reason": "wrong"},
        {"rating": "up", "comment": "great"},
        {"rating": "down", "reason": "boring"},
        {"rating": "meh"},
        {"rating": "down", "reason": "other", "comment": "x" * 501},
    ],
)
async def test_bad_feedback_is_refused(db_client, db_session, settings, world, body):
    client = await as_user(db_client, db_session, settings, world["member"])
    assert (await vote(client, world["answer"].id, **body)).status_code == 422


async def test_changing_the_vote_keeps_one_row(db_client, db_session, settings, world):
    client = await as_user(db_client, db_session, settings, world["member"])
    first = await vote(client, world["answer"].id, rating="down", reason="wrong")
    second = await vote(client, world["answer"].id, rating="up")
    assert first.status_code == second.status_code == 200
    rows = (
        (
            await db_session.execute(
                select(Feedback)
                .where(Feedback.message_id == world["answer"].id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert (rows[0].rating, rows[0].reason, rows[0].comment) == ("up", None, None)


async def test_no_escalation_offer_when_already_escalated(db_client, db_session, settings, world):
    db_session.add(
        Escalation(
            workspace_id=world["answer"].workspace_id,
            user_id=world["member"].id,
            message_id=world["answer"].id,
            question="When is the DBMS exam?",
        )
    )
    await db_session.flush()
    client = await as_user(db_client, db_session, settings, world["member"])
    response = await vote(client, world["answer"].id, rating="down", reason="incomplete")
    assert response.json()["offer_escalation"] is False


@pytest.mark.parametrize(
    ("who", "target"),
    [
        ("member", "classmate_answer"),  # same workspace, someone else's answer (IDOR)
        ("stranger", "answer"),  # another workspace
        ("guest", "other_guest_answer"),  # another guest's demo answer
        ("guest", "answer"),  # a private workspace's answer
    ],
)
async def test_someone_elses_answer_is_404(db_client, db_session, settings, world, who, target):
    client = await as_user(db_client, db_session, settings, world[who])
    response = await vote(client, world[target].id, rating="down", reason="wrong")
    assert response.status_code == 404
    assert await db_session.scalar(select(func.count()).select_from(Feedback)) == 0


async def test_a_question_or_a_missing_id_is_404(db_client, db_session, settings, world):
    client = await as_user(db_client, db_session, settings, world["member"])
    assert (await vote(client, uuid.uuid4(), rating="up")).status_code == 404
    own_question = await db_session.scalar(
        select(Message.id).where(
            Message.conversation_id == world["answer"].conversation_id, Message.role == "user"
        )
    )
    assert (await vote(client, own_question, rating="up")).status_code == 404


async def test_guests_rate_their_own_answers_without_an_escalation_offer(
    db_client, db_session, settings, world
):
    client = await as_user(db_client, db_session, settings, world["guest"])
    response = await vote(client, world["guest_answer"].id, rating="down", reason="wrong")
    assert response.status_code == 200
    assert response.json()["offer_escalation"] is False  # guests can't escalate


async def test_not_logged_in_is_401(db_client, world):
    db_client.cookies.set("csrf_token", "anon", domain="test.local")
    response = await db_client.put(
        f"/messages/{world['answer'].id}/feedback",
        json={"rating": "up"},
        headers={"X-CSRF-Token": "anon"},
    )
    assert response.status_code == 401


async def test_csrf_header_is_required(db_client, db_session, settings, world):
    client = await as_user(db_client, db_session, settings, world["member"])
    response = await client.put(f"/messages/{world['answer'].id}/feedback", json={"rating": "up"})
    assert response.status_code == 403


async def test_daily_limit(app, db_client, db_session, settings, world):
    app.state.settings.FEEDBACK_PER_DAY = 2
    try:
        client = await as_user(db_client, db_session, settings, world["member"])
        for _ in range(2):
            assert (await vote(client, world["answer"].id, rating="up")).status_code == 200
        assert (await vote(client, world["answer"].id, rating="up")).status_code == 429
    finally:
        app.state.settings.FEEDBACK_PER_DAY = 300
