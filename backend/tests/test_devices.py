"""SPEC A11-A13 + change password: device cookie, new-login email, Devices page, the
3-device limit, logging out one device or all others.

Each "device" is its own HTTP client (its own cookie jar) with its own User-Agent.
"""

import datetime as dt
import logging

import pytest
from sqlalchemy import select

from app.core.security import create_access_token, utcnow, verify_password
from app.models import AuditLog, UserSession
from app.services.authentication.sessions import ACCESS_COOKIE, DEVICE_COOKIE
from tests.auth_helpers import PASSWORD, csrf, log_in, make_active_user, make_guest
from tests.factories import make_workspace

CHROME_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0.0.0 Safari/537.36"
)
SAFARI_IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)
FIREFOX_ANDROID = "Mozilla/5.0 (Android 15; Mobile; rv:140.0) Gecko/140.0 Firefox/140.0"
EDGE_WIN = CHROME_WIN + " Edg/140.0.0.0"
NEW_PASSWORD = "violet tram 77 ladder"


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse", name="CSE Dept", email_domain="college.edu")


@pytest.fixture
async def user(db_session, ws):
    return await make_active_user(db_session, ws, email="ravi@college.edu")


async def login(client, ua=CHROME_WIN, password=PASSWORD):
    return await client.post(
        "/w/cse/auth/login",
        json={"email": "ravi@college.edu", "password": password},
        headers={"User-Agent": ua},
    )


async def devices(client):
    response = await client.get("/me/sessions")
    assert response.status_code == 200, response.text
    return response.json()


# --- A11: device cookie and the new-login email ---------------------------------------------


async def test_login_sets_a_long_lived_httponly_device_cookie(db_client, user):
    response = await login(db_client)
    assert response.status_code == 200
    header = next(
        h for h in response.headers.get_list("set-cookie") if h.startswith(f"{DEVICE_COOKIE}=")
    )
    low = header.lower()
    assert "httponly" in low and "secure" in low and "samesite=lax" in low and "path=/" in low
    assert "max-age=34560000" in low  # 400 days


async def test_first_login_from_a_device_sends_an_email_without_ip(db_client, user, outbox):
    await login(db_client, ua=SAFARI_IPHONE)
    [message] = outbox
    assert message.to == "ravi@college.edu"
    assert message.subject == "New sign-in to your AskDesk account"
    assert "Safari on iPhone" in message.text
    assert "(India time)" in message.text
    assert "/w/cse/forgot-password" in message.text and "Not you?" in message.text
    assert "127.0.0.1" not in message.text and "testclient" not in message.text


async def test_same_device_again_sends_no_email_and_keeps_one_session(
    db_client, db_session, user, outbox
):
    await login(db_client)
    await login(db_client)  # same cookie jar = same device id
    assert len(outbox) == 1
    rows = (await db_session.execute(select(UserSession))).scalars().all()
    assert sorted((r.revoked_reason or "active") for r in rows) == ["active", "same_device"]


async def test_another_browser_is_a_new_device(db_client, make_client, user, outbox):
    await login(db_client)
    await login(make_client(), ua=FIREFOX_ANDROID)
    assert [("Firefox on Android" in m.text) for m in outbox] == [False, True]


# --- A12: the Devices page -------------------------------------------------------------------


async def test_devices_lists_each_signed_in_browser_and_marks_this_one(
    db_client, make_client, user
):
    phone = make_client()
    await login(db_client)
    await login(phone, ua=SAFARI_IPHONE)
    listed = await devices(db_client)
    assert {(d["browser"], d["os"], d["current"]) for d in listed} == {
        ("Chrome", "Windows", True),
        ("Safari", "iPhone", False),
    }
    assert {d["current"] for d in await devices(phone) if d["os"] == "iPhone"} == {True}
    for d in listed:
        assert d["first_seen"] and d["last_active"]
        assert set(d) == {"id", "browser", "os", "first_seen", "last_active", "current"}


async def test_log_out_one_device_ends_it_at_once(db_client, db_session, make_client, user):
    phone = make_client()
    await login(db_client)
    await login(phone, ua=SAFARI_IPHONE)
    assert (await phone.get("/me")).status_code == 200
    phone_id = next(d["id"] for d in await devices(db_client) if not d["current"])
    response = await db_client.delete(f"/me/sessions/{phone_id}", headers=csrf(db_client))
    assert response.status_code == 204
    # The phone's 15-minute access token stops working now, and so does its refresh.
    assert (await phone.get("/me")).status_code == 401
    assert (await phone.post("/auth/refresh", headers=csrf(phone))).status_code == 401
    assert (await db_client.get("/me")).status_code == 200
    entry = (
        await db_session.execute(select(AuditLog).where(AuditLog.action == "session_revoked"))
    ).scalar_one()
    assert entry.details == {"device": "Safari on iPhone"}


async def test_log_out_this_device_clears_the_cookies(db_client, user):
    await login(db_client)
    [here] = await devices(db_client)
    response = await db_client.delete(f"/me/sessions/{here['id']}", headers=csrf(db_client))
    assert response.status_code == 204
    assert ACCESS_COOKIE not in db_client.cookies
    assert (await db_client.get("/me")).status_code == 401


async def test_another_users_session_is_404(db_client, db_session, settings, make_client, ws, user):
    other = await make_active_user(db_session, ws, email="sita@college.edu")
    other_client = make_client()
    await log_in(other_client, db_session, settings, other)
    [theirs] = await devices(other_client)
    await login(db_client)
    response = await db_client.delete(f"/me/sessions/{theirs['id']}", headers=csrf(db_client))
    assert response.status_code == 404
    assert (await other_client.get("/me")).status_code == 200


async def test_unknown_and_ended_sessions_are_404(db_client, make_client, user):
    phone = make_client()
    await login(db_client)
    await login(phone, ua=SAFARI_IPHONE)
    phone_id = next(d["id"] for d in await devices(db_client) if not d["current"])
    first = await db_client.delete(f"/me/sessions/{phone_id}", headers=csrf(db_client))
    again = await db_client.delete(f"/me/sessions/{phone_id}", headers=csrf(db_client))
    unknown = await db_client.delete(
        "/me/sessions/00000000-0000-0000-0000-000000000000", headers=csrf(db_client)
    )
    assert (first.status_code, again.status_code, unknown.status_code) == (204, 404, 404)


async def test_log_out_all_other_devices(db_client, db_session, make_client, user):
    others = [make_client(), make_client()]
    await login(db_client)
    await login(others[0], ua=SAFARI_IPHONE)
    await login(others[1], ua=FIREFOX_ANDROID)
    response = await db_client.post("/me/sessions/revoke-others", headers=csrf(db_client))
    assert response.status_code == 200 and response.json() == {"logged_out": 2}
    for other in others:
        assert (await other.get("/me")).status_code == 401
    assert [d["current"] for d in await devices(db_client)] == [True]
    entry = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.action == "sessions_revoked_others")
        )
    ).scalar_one()
    assert entry.details == {"logged_out": 2}


async def test_devices_need_an_account(db_client, db_session, settings, ws):
    demo = await make_workspace(db_session, slug=settings.DEMO_WORKSPACE_SLUG, is_demo=True)
    anonymous = await db_client.get("/me/sessions")
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    guest = await db_client.get("/me/sessions")
    assert (anonymous.status_code, guest.status_code) == (401, 403)


# --- A13: at most 3 devices ------------------------------------------------------------------


async def test_a_fourth_device_logs_out_the_oldest_and_the_email_says_so(
    db_client, make_client, user, outbox
):
    first = db_client
    await login(first, ua=EDGE_WIN)
    for ua in (SAFARI_IPHONE, FIREFOX_ANDROID):
        await login(make_client(), ua=ua)
    assert (await first.get("/me")).status_code == 200
    fourth = make_client()
    await login(fourth, ua=CHROME_WIN)
    assert (await first.get("/me")).status_code == 401  # the oldest (Edge) is gone
    assert (await first.post("/auth/refresh", headers=csrf(first))).status_code == 401
    listed = await devices(fourth)
    assert len(listed) == 3 and "Edge" not in {d["browser"] for d in listed}
    email = outbox[-1].text
    assert "at most 3 devices" in email and "Edge on Windows" in email


async def test_the_device_limit_is_a_setting(app, db_client, make_client, user, outbox):
    app.state.settings.MAX_SESSIONS_PER_USER = 1
    phone = make_client()
    await login(db_client)
    await login(phone, ua=SAFARI_IPHONE)
    assert (await db_client.get("/me")).status_code == 401
    assert (await phone.get("/me")).status_code == 200
    assert "at most 1 devices" in outbox[-1].text


# --- old tokens, logs --------------------------------------------------------------------------


async def test_an_access_token_without_a_session_id_is_refused(db_client, settings, user):
    old_style = create_access_token(
        settings,
        user_id=user.id,
        workspace_id=user.workspace_id,
        session_version=user.session_version,
        expires_at=utcnow() + dt.timedelta(minutes=5),
    )
    db_client.cookies.set(ACCESS_COOKIE, old_style, domain="test.local")
    assert (await db_client.get("/me")).status_code == 401


async def test_the_device_id_is_never_logged(db_client, user, caplog):
    caplog.set_level(logging.DEBUG)
    response = await login(db_client)
    device_id = response.cookies.get(DEVICE_COOKIE)
    assert device_id and device_id not in caplog.text


# --- change password (SPEC A15) ----------------------------------------------------------------


async def change(client, current=PASSWORD, new=NEW_PASSWORD):
    return await client.post(
        "/me/password",
        json={"current_password": current, "new_password": new},
        headers=csrf(client),
    )


async def test_change_password_logs_out_the_other_devices_only(
    db_client, db_session, make_client, user
):
    phone = make_client()
    await login(db_client)
    await login(phone, ua=SAFARI_IPHONE)
    response = await change(db_client)
    assert response.status_code == 204
    await db_session.refresh(user)
    assert verify_password(user.password_hash, NEW_PASSWORD)
    assert (await db_client.get("/me")).status_code == 200
    assert (await phone.get("/me")).status_code == 401
    entry = (
        await db_session.execute(select(AuditLog).where(AuditLog.action == "password_change"))
    ).scalar_one()
    assert entry.details == {"other_devices_logged_out": 1}
    assert NEW_PASSWORD not in str(entry.details)


async def test_change_password_needs_the_current_password(db_client, db_session, user):
    await login(db_client)
    response = await change(db_client, current="not-my-password-1")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "invalid_credentials"
    await db_session.refresh(user)
    assert verify_password(user.password_hash, PASSWORD)


async def test_change_password_refuses_weak_ones(db_client, user):
    await login(db_client)
    for weak in ("password123", "short", "ravi-is-the-best-1"):
        response = await change(db_client, new=weak)
        assert response.status_code == 422, weak


async def test_wrong_current_passwords_lead_to_the_lockout(app, db_client, redis, user):
    await login(db_client)
    app.state.settings.LOGIN_LIMIT_PER_MINUTE = 100
    statuses = [
        (await change(db_client, current=f"wrong-password-{i}")).status_code for i in range(11)
    ]
    assert statuses[:10] == [403] * 10 and statuses[10] == 429


async def test_change_password_ends_old_reset_links_and_half_done_2fa_logins(
    db_client, db_session, make_client, settings, ws, outbox
):
    # 9C Q9: a reset link mailed before the change, and a 2FA login started with the OLD
    # password, must not work after it.
    from tests.auth_helpers import totp_code
    from tests.test_password_reset import token_from

    staff = await make_active_user(db_session, ws, role="staff", email="sita@college.edu")
    attacker = make_client()
    first = await attacker.post(
        f"/w/{ws.slug}/auth/login", json={"email": staff.email, "password": PASSWORD}
    )
    assert first.json()["two_factor_required"] is True  # the old password was known
    await db_client.post(f"/w/{ws.slug}/auth/password-reset", json={"email": staff.email})
    old_link = token_from(outbox[-1])
    staff_client = make_client()
    await log_in(staff_client, db_session, settings, staff)
    assert (await change(staff_client)).status_code == 204
    late = await attacker.post("/auth/2fa/verify", json={"code": totp_code()})
    assert late.status_code == 401
    reset = await db_client.post(
        "/auth/password-reset/confirm", json={"token": old_link, "password": "another-pass-9911"}
    )
    assert reset.status_code == 400
