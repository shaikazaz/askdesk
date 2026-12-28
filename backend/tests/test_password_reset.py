"""SPEC A5: password reset with a single-use 30-minute token that logs out every session."""

import datetime as dt
import re

import pytest
from sqlalchemy import select

from app.core.security import utcnow, verify_password
from app.models import EmailToken, RefreshToken
from tests.auth_helpers import PASSWORD, csrf, log_in, make_active_user
from tests.factories import make_workspace

NEW_PASSWORD = "brand-new-password-9"


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse", email_domain="college.edu")


@pytest.fixture
async def user(db_session, ws):
    return await make_active_user(db_session, ws, email="ravi@college.edu")


def token_from(message) -> str:
    match = re.search(r"/reset-password#token=([A-Za-z0-9_-]+)", message.text)
    assert match, message.text
    return match.group(1)


async def ask_reset(client, email="ravi@college.edu"):
    return await client.post("/w/cse/auth/password-reset", json={"email": email})


async def confirm(client, token, password=NEW_PASSWORD):
    return await client.post(
        "/auth/password-reset/confirm", json={"token": token, "password": password}
    )


async def test_reset_request_sends_a_30_minute_link(db_client, db_session, user, outbox):
    response = await ask_reset(db_client, email="RAVI@college.edu")
    assert response.status_code == 202
    [message] = outbox
    assert message.to == "ravi@college.edu"
    token_from(message)
    row = (await db_session.execute(select(EmailToken))).scalar_one()
    assert row.purpose == "reset_password"
    assert dt.timedelta(minutes=29) < row.expires_at - utcnow() <= dt.timedelta(minutes=30)


async def test_unknown_email_gets_the_same_202_and_no_email(db_client, user, outbox):
    known = await ask_reset(db_client)
    unknown = await ask_reset(db_client, email="nobody@college.edu")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert [m.to for m in outbox] == ["ravi@college.edu"]


async def test_unverified_account_gets_no_reset_email(db_client, db_session, user, outbox):
    user.is_active = False
    await db_session.flush()
    assert (await ask_reset(db_client)).status_code == 202
    assert outbox == []


async def test_reset_changes_the_password(db_client, db_session, user, outbox):
    await ask_reset(db_client)
    response = await confirm(db_client, token_from(outbox[0]))
    assert response.status_code == 204
    await db_session.refresh(user)
    assert verify_password(user.password_hash, NEW_PASSWORD)
    assert not verify_password(user.password_hash, PASSWORD)

    old = await db_client.post(
        "/w/cse/auth/login", json={"email": "ravi@college.edu", "password": PASSWORD}
    )
    assert old.status_code == 401
    new = await db_client.post(
        "/w/cse/auth/login", json={"email": "ravi@college.edu", "password": NEW_PASSWORD}
    )
    assert new.status_code == 200


async def test_reset_logs_out_every_session(
    db_client, make_client, db_session, settings, user, outbox
):
    phone = await log_in(make_client(), db_session, settings, user)
    laptop = await log_in(make_client(), db_session, settings, user)
    assert (await phone.get("/me")).status_code == 200

    await ask_reset(db_client)
    assert (await confirm(db_client, token_from(outbox[0]))).status_code == 204

    for device in (phone, laptop):
        assert (await device.get("/me")).status_code == 401  # access token is dead at once
        assert (await device.post("/auth/refresh", headers=csrf(device))).status_code == 401
    tokens = (await db_session.execute(select(RefreshToken))).scalars().all()
    assert len(tokens) == 2 and all(t.revoked_at is not None for t in tokens)


async def test_reset_token_works_only_once(db_client, user, outbox):
    await ask_reset(db_client)
    token = token_from(outbox[0])
    assert (await confirm(db_client, token)).status_code == 204
    again = await confirm(db_client, token, password="a-third-password-3")
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"


async def test_expired_reset_token_is_rejected(db_client, db_session, user, outbox):
    await ask_reset(db_client)
    row = (await db_session.execute(select(EmailToken))).scalar_one()
    row.expires_at = utcnow() - dt.timedelta(seconds=1)
    await db_session.flush()
    assert (await confirm(db_client, token_from(outbox[0]))).status_code == 400
    await db_session.refresh(user)
    assert verify_password(user.password_hash, PASSWORD)


async def test_a_new_request_kills_the_older_link(app, db_client, user, outbox):
    app.state.settings.EMAIL_PER_ADDRESS_MINUTES = 0  # 9C Q4 would skip the second email
    await ask_reset(db_client)
    await ask_reset(db_client)
    first, second = token_from(outbox[0]), token_from(outbox[1])
    assert (await confirm(db_client, first)).status_code == 400
    assert (await confirm(db_client, second)).status_code == 204


async def test_weak_new_password_is_rejected_and_token_kept(db_client, user, outbox):
    await ask_reset(db_client)
    token = token_from(outbox[0])
    weak = await confirm(db_client, token, password="short")
    assert weak.status_code == 422
    assert (await confirm(db_client, token)).status_code == 204


async def test_reset_with_a_garbage_token_is_400(db_client, user):
    assert (await confirm(db_client, "not-a-real-token")).status_code == 400


async def test_one_reset_email_per_address_per_10_minutes(db_client, user, outbox):
    # 9C Q4: a stranger can't fill someone's inbox; the answer is still 202
    assert (await ask_reset(db_client)).status_code == 202
    assert (await ask_reset(db_client)).status_code == 202
    assert len(outbox) == 1


async def test_known_and_unknown_emails_answer_after_the_same_floor(app, db_client, user, outbox):
    # 9C2 AC5: a real account does more work (token + email); the answer time is padded
    import time

    app.state.settings.EMAIL_RESPONSE_FLOOR_MS = 300
    app.state.settings.EMAIL_PER_ADDRESS_MINUTES = 0
    timings = {}
    for email in (user.email, "nobody-here@college.edu"):
        start = time.perf_counter()
        response = await db_client.post("/w/cse/auth/password-reset", json={"email": email})
        timings[email] = time.perf_counter() - start
        assert response.status_code == 202
    assert all(t >= 0.29 for t in timings.values())
    assert abs(timings[user.email] - timings["nobody-here@college.edu"]) < 0.15
