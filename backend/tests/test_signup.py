"""SPEC A2: signup with email verification (single-use 24-hour token stored hashed).
9C Q6: signup takes only the email; the password is chosen on the verify page."""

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


async def signup(client, email="ravi@college.edu", slug="cse"):
    return await client.post(f"/w/{slug}/auth/signup", json={"email": email})


async def verify(client, token, password=GOOD_PASSWORD):
    return await client.post("/auth/verify-email", json={"token": token, "password": password})


@pytest.fixture
def many_emails(app):
    """Lift the 1-email-per-address-per-10-minutes limit (9C Q4) for tests that sign up twice."""
    app.state.settings.EMAIL_PER_ADDRESS_MINUTES = 0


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
    assert user.password_hash is None  # 9C Q6: chosen on the verify page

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

    first = await verify(db_client, token)
    assert first.status_code == 200 and first.json() == {"status": "verified"}
    user = await get_user(db_session, ws)
    assert user.is_active and user.email_verified_at is not None
    assert verify_password(user.password_hash, GOOD_PASSWORD)

    again = await verify(db_client, token, "another-good-password")
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"


async def test_expired_token_is_rejected(db_client, db_session, ws, outbox):
    await signup(db_client)
    token = token_from(outbox[0])
    row = (await db_session.execute(select(EmailToken))).scalar_one()
    row.expires_at = utcnow() - dt.timedelta(seconds=1)
    await db_session.flush()

    response = await verify(db_client, token)
    assert response.status_code == 400
    assert not (await get_user(db_session, ws)).is_active


@pytest.mark.parametrize("token", ["made-up-token", "x" * 200])
async def test_unknown_token_is_rejected(db_client, ws, token):
    response = await verify(db_client, token)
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
    db_client, db_session, ws, outbox, many_emails
):
    await signup(db_client)
    await signup(db_client)  # the "Resend" button
    old_token, new_token = token_from(outbox[0]), token_from(outbox[1])

    assert (await verify(db_client, old_token)).status_code == 400
    assert (await verify(db_client, new_token, "second-password-2")).status_code == 200
    user = await get_user(db_session, ws)
    assert verify_password(user.password_hash, "second-password-2")


async def test_a_stranger_cannot_preset_the_password(
    db_client, db_session, ws, outbox, many_emails
):
    # 9C Q6: before, re-signing up an unverified email replaced its password, and the real
    # owner's click on the link activated the stranger's password.
    await signup(db_client)  # the real owner
    await db_client.post("/w/cse/auth/signup", json={"email": "ravi@college.edu", "password": "x"})
    user = await get_user(db_session, ws)
    assert user.password_hash is None
    assert (
        await verify(db_client, token_from(outbox[-1]), "owners-own-pass-42")
    ).status_code == 200
    response = await db_client.post(
        "/w/cse/auth/login", json={"email": "ravi@college.edu", "password": "x"}
    )
    assert response.status_code == 401


async def test_a_weak_password_on_the_verify_page_keeps_the_link(db_client, db_session, ws, outbox):
    await signup(db_client)
    token = token_from(outbox[0])
    weak = await verify(db_client, token, "password123")
    assert weak.status_code == 422
    assert not (await get_user(db_session, ws)).is_active
    assert (await verify(db_client, token, "ravi-college-edu")).status_code == 422  # email name
    assert (await verify(db_client, token)).status_code == 200


async def test_one_email_per_address_per_10_minutes(db_client, ws, outbox):
    # 9C Q4: still 202 for the user, no second email
    assert (await signup(db_client)).status_code == 202
    assert (await signup(db_client)).status_code == 202
    assert len(outbox) == 1
    assert (await signup(db_client, email="sita@college.edu")).status_code == 202
    assert len(outbox) == 2


async def test_the_daily_email_cap_stops_sending_but_answers_202(app, db_client, ws, outbox):
    app.state.settings.EMAIL_DAILY_CAP = 2
    for name in ("a", "b", "c"):
        assert (await signup(db_client, email=f"{name}@college.edu")).status_code == 202
    assert [m.to for m in outbox] == ["a@college.edu", "b@college.edu"]


@pytest.mark.parametrize(
    ("email", "message"),
    [
        ("ravi@gmail.com", "@college.edu"),
        ("ravi@sub.college.edu", "@college.edu"),
        ("not-an-email", "valid email"),
    ],
)
async def test_bad_signups_are_rejected(db_client, db_session, ws, outbox, email, message):
    response = await signup(db_client, email=email)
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


async def test_unverified_user_cannot_log_in(db_client, db_session, ws):
    # A new sign-up has no password at all: the normal "incorrect" answer.
    await signup(db_client)
    response = await db_client.post(
        "/w/cse/auth/login", json={"email": "ravi@college.edu", "password": GOOD_PASSWORD}
    )
    assert response.status_code == 401
    # An old (pre-9C) unverified account with a password still gets "confirm your email".
    await make_active_user(
        db_session, ws, email="old@college.edu", is_active=False, email_verified_at=None
    )
    response = await db_client.post(
        "/w/cse/auth/login", json={"email": "old@college.edu", "password": PASSWORD}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "email_not_verified"


async def test_verified_user_can_log_in(db_client, ws, outbox):
    await signup(db_client)
    await verify(db_client, token_from(outbox[0]))
    response = await db_client.post(
        "/w/cse/auth/login", json={"email": "ravi@college.edu", "password": GOOD_PASSWORD}
    )
    assert response.status_code == 200
    assert response.json()["email"] == "ravi@college.edu"


async def test_the_public_workspace_info_names_the_email_domain(db_client, db_session, ws):
    # ST12: the sign-up page shows "Use your @college.edu email"
    body = (await db_client.get("/w/cse/public")).json()
    assert body == {
        "slug": "cse",
        "name": "CSE Dept",
        "email_domain": "college.edu",
        "signup_open": True,
    }
    await make_workspace(db_session, slug="demo-x", is_demo=True)
    assert (await db_client.get("/w/demo-x/public")).json()["signup_open"] is False
    assert (await db_client.get("/w/nope-ws/public")).status_code == 404
