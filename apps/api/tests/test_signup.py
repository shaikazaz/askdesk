"""SPEC A2: signup with email verification (single-use 24-hour token stored hashed)."""

import datetime as dt
import re

import pytest
from sqlalchemy import select

from app.core.security import hash_token, utcnow, verify_password
from app.models import EmailToken, User
from tests.auth_helpers import PASSWORD, make_active_user
from tests.factories import make_workspace

GOOD_PASSWORD = "a-good-long-password"


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse", name="CSE Dept", email_domain="college.edu")


def token_from(message) -> str:
    match = re.search(r"/verify-email#token=([A-Za-z0-9_-]+)", message.text)
    assert match, message.text
    return match.group(1)


async def signup(client, email="ravi@college.edu", password=GOOD_PASSWORD, slug="cse"):
    return await client.post(f"/w/{slug}/auth/signup", json={"email": email, "password": password})


async def get_user(session, ws, email="ravi@college.edu"):
    return (
        await session.execute(select(User).where(User.workspace_id == ws.id, User.email == email))
    ).scalar_one_or_none()


async def test_signup_creates_inactive_user_and_sends_link(db_client, db_session, ws, outbox):
    response = await signup(db_client, email="  Ravi@College.EDU ")
    assert response.status_code == 202
    assert response.json()["status"] == "accepted"

    user = await get_user(db_session, ws)
    assert user is not None and user.role == "member"
    assert not user.is_active and user.email_verified_at is None
    assert user.password_hash.startswith("$argon2id$")
    assert verify_password(user.password_hash, GOOD_PASSWORD)

    [message] = outbox
    assert message.to == "ravi@college.edu"
    assert "CSE Dept" in message.text
    assert token_from(message)
    assert "?token=" not in message.text  # after "#": never sent to a server or logged


async def test_token_is_stored_hashed_with_24_hours(db_client, db_session, ws, outbox):
    await signup(db_client)
    token = token_from(outbox[0])
    rows = (await db_session.execute(select(EmailToken))).scalars().all()
    assert len(rows) == 1
    assert rows[0].token_hash == hash_token(token) and rows[0].token_hash != token
    assert rows[0].purpose == "verify_email"
    lifetime = rows[0].expires_at - utcnow()
    assert dt.timedelta(hours=23, minutes=59) < lifetime <= dt.timedelta(hours=24)


async def test_verify_activates_account_once(db_client, db_session, ws, outbox):
    await signup(db_client)
    token = token_from(outbox[0])

    first = await db_client.post("/auth/verify-email", json={"token": token})
    assert first.status_code == 200 and first.json() == {"status": "verified"}
    user = await get_user(db_session, ws)
    assert user.is_active and user.email_verified_at is not None

    again = await db_client.post("/auth/verify-email", json={"token": token})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"


async def test_expired_token_is_rejected(db_client, db_session, ws, outbox):
    await signup(db_client)
    token = token_from(outbox[0])
    row = (await db_session.execute(select(EmailToken))).scalar_one()
    row.expires_at = utcnow() - dt.timedelta(seconds=1)
    await db_session.flush()

    response = await db_client.post("/auth/verify-email", json={"token": token})
    assert response.status_code == 400
    assert not (await get_user(db_session, ws)).is_active


@pytest.mark.parametrize("token", ["made-up-token", "x" * 200])
async def test_unknown_token_is_rejected(db_client, ws, token):
    response = await db_client.post("/auth/verify-email", json={"token": token})
    assert response.status_code == 400
    assert response.json()["error"]["message"] == "This link is invalid or has expired."


async def test_verify_token_cannot_reset_a_password(db_client, ws, outbox):
    await signup(db_client)
    token = token_from(outbox[0])
    response = await db_client.post(
        "/auth/password-reset/confirm", json={"token": token, "password": "another-password-1"}
    )
    assert response.status_code == 400


async def test_existing_account_gets_same_202_and_no_new_user(db_client, db_session, ws, outbox):
    existing = await make_active_user(db_session, ws, email="ravi@college.edu")
    response = await signup(db_client)
    assert response.status_code == 202
    assert response.json() == {"status": "accepted", "message": response.json()["message"]}

    users = (await db_session.execute(select(User))).scalars().all()
    assert [u.id for u in users] == [existing.id]
    assert verify_password(existing.password_hash, PASSWORD)  # password not changed
    [message] = outbox
    assert "already has an account" in message.text
    assert "#token=" not in message.text


async def test_same_body_for_new_and_existing_email(db_client, db_session, ws):
    await make_active_user(db_session, ws, email="taken@college.edu")
    new = await signup(db_client, email="fresh@college.edu")
    taken = await signup(db_client, email="taken@college.edu")
    assert new.status_code == taken.status_code == 202
    assert new.json() == taken.json()


async def test_signing_up_again_before_verifying_resends_and_kills_old_link(
    db_client, db_session, ws, outbox
):
    await signup(db_client, password="first-password-1")
    await signup(db_client, password="second-password-2")
    old_token, new_token = token_from(outbox[0]), token_from(outbox[1])

    assert (
        await db_client.post("/auth/verify-email", json={"token": old_token})
    ).status_code == 400
    assert (
        await db_client.post("/auth/verify-email", json={"token": new_token})
    ).status_code == 200
    user = await get_user(db_session, ws)
    assert verify_password(user.password_hash, "second-password-2")  # the newest sign-up wins


@pytest.mark.parametrize(
    ("email", "password", "message"),
    [
        ("ravi@gmail.com", GOOD_PASSWORD, "@college.edu"),
        ("ravi@sub.college.edu", GOOD_PASSWORD, "@college.edu"),
        ("not-an-email", GOOD_PASSWORD, "valid email"),
        ("ravi@college.edu", "short", "at least 10"),
        ("ravi@college.edu", "x" * 129, "at most 128"),
    ],
)
async def test_bad_signups_are_rejected(
    db_client, db_session, ws, outbox, email, password, message
):
    response = await signup(db_client, email=email, password=password)
    assert response.status_code == 422
    assert message in response.json()["error"]["message"]
    assert outbox == []
    assert (await db_session.execute(select(User))).first() is None


async def test_unknown_workspace_is_404(db_client, outbox):
    response = await signup(db_client, slug="no-such-ws")
    assert response.status_code == 404
    assert outbox == []


async def test_demo_workspace_has_no_signup(db_client, db_session, outbox):
    await make_workspace(db_session, slug="demo-ws", is_demo=True)
    response = await signup(db_client, slug="demo-ws", email="a@example.edu")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "signup_closed"


async def test_unverified_user_cannot_log_in(db_client, ws):
    await signup(db_client)
    response = await db_client.post(
        "/w/cse/auth/login", json={"email": "ravi@college.edu", "password": GOOD_PASSWORD}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "email_not_verified"


async def test_verified_user_can_log_in(db_client, ws, outbox):
    await signup(db_client)
    await db_client.post("/auth/verify-email", json={"token": token_from(outbox[0])})
    response = await db_client.post(
        "/w/cse/auth/login", json={"email": "ravi@college.edu", "password": GOOD_PASSWORD}
    )
    assert response.status_code == 200
    assert response.json()["email"] == "ravi@college.edu"
