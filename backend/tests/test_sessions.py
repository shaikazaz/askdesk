"""SPEC A3: login cookies, refresh rotation with reuse detection, logout and GET /me."""

import datetime as dt

import pytest
from sqlalchemy import select

from app.core.security import create_access_token, hash_token, utcnow
from app.models import RefreshToken
from app.services.authentication.sessions import ACCESS_COOKIE, REFRESH_COOKIE, set_session_cookies
from tests.auth_helpers import PASSWORD, csrf, log_in, make_active_user
from tests.factories import make_workspace

BAD_LOGIN = "Email or password is incorrect."


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse", name="CSE Dept", email_domain="college.edu")


@pytest.fixture
async def user(db_session, ws):
    # Password-only login (SPEC A3). The 2FA step is tested in test_two_factor.py.
    return await make_active_user(
        db_session, ws, email="ravi@college.edu", role="staff", two_factor=False
    )


def cookie_headers(response) -> dict[str, str]:
    """Set-Cookie headers by cookie name (httpx or Starlette response)."""
    headers = response.headers
    values = (
        headers.get_list("set-cookie")
        if hasattr(headers, "get_list")
        else (headers.getlist("set-cookie"))
    )
    return {h.split("=", 1)[0]: h for h in values}


async def login(client, email="ravi@college.edu", password=PASSWORD):
    return await client.post("/w/cse/auth/login", json={"email": email, "password": password})


async def refresh(client):
    return await client.post("/auth/refresh", headers=csrf(client))


async def test_login_sets_three_cookies_with_safe_flags(db_client, user):
    response = await login(db_client)
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "ravi@college.edu" and body["role"] == "staff"
    assert body["workspace"] == {
        "slug": "cse",
        "name": "CSE Dept",
        "is_demo": False,
        "example_questions": [],
        "roll_number_pattern": None,  # SPEC I4: none set in this workspace
        # 9E E1: the default lists (no branches set in this workspace)
        "profile_options": {"programmes": [], "years": [1, 2, 3, 4], "levels": ["UG", "PG"]},
        "demo_today": None,  # 9F: only a demo workspace has a fixed date
    }
    assert body["is_guest"] is False

    cookies = cookie_headers(response)
    access, refresh_c, csrf_c = (
        cookies["access_token"],
        cookies["refresh_token"],
        cookies["csrf_token"],
    )
    for header in (access, refresh_c, csrf_c):
        assert "Secure" in header and "SameSite=lax" in header
    assert "HttpOnly" in access and "HttpOnly" in refresh_c
    assert "HttpOnly" not in csrf_c  # the web app must read it to send X-CSRF-Token
    assert "Max-Age=900" in access  # 15 minutes
    assert "Max-Age=604800" in refresh_c  # 7 days
    assert "Path=/auth" in refresh_c  # only sent to /auth/... (refresh, logout)


def test_refresh_cookie_path_includes_the_api_prefix(settings):
    from fastapi import Response

    from app.services.authentication.sessions import IssuedSession

    prod_like = settings.model_copy(update={"API_PATH_PREFIX": "/api", "COOKIE_SECURE": True})
    now = utcnow()
    issued = IssuedSession(
        "a", now + dt.timedelta(minutes=15), "r", now + dt.timedelta(days=7), "c"
    )
    response = Response()
    set_session_cookies(response, prod_like, issued)
    assert "Path=/api/auth" in cookie_headers(response)["refresh_token"]


def test_secure_flag_can_be_turned_off_for_local_http(settings):
    from fastapi import Response

    from app.services.authentication.sessions import IssuedSession

    local = settings.model_copy(update={"COOKIE_SECURE": False})
    now = utcnow()
    issued = IssuedSession(
        "a", now + dt.timedelta(minutes=15), "r", now + dt.timedelta(days=7), "c"
    )
    response = Response()
    set_session_cookies(response, local, issued)
    assert all("Secure" not in h for h in cookie_headers(response).values())


async def test_me_returns_the_logged_in_user(db_client, user):
    await login(db_client)
    response = await db_client.get("/me")
    assert response.status_code == 200
    assert response.json()["id"] == str(user.id)
    assert response.json()["guest_expires_at"] is None


async def test_me_without_login_is_401(db_client):
    response = await db_client.get("/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


@pytest.mark.parametrize(
    ("email", "password"),
    [("ravi@college.edu", "wrong-password-1"), ("nobody@college.edu", PASSWORD)],
)
async def test_wrong_password_and_unknown_email_look_the_same(db_client, user, email, password):
    response = await login(db_client, email=email, password=password)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"
    assert response.json()["error"]["message"] == BAD_LOGIN
    assert "set-cookie" not in response.headers


async def test_login_email_is_case_insensitive(db_client, user):
    assert (await login(db_client, email=" RAVI@College.edu")).status_code == 200


async def test_login_to_unknown_workspace_is_404(db_client):
    response = await db_client.post(
        "/w/nope/auth/login", json={"email": "a@b.edu", "password": PASSWORD}
    )
    assert response.status_code == 404


async def test_login_records_last_login(db_client, db_session, user):
    assert user.last_login_at is None
    await login(db_client)
    await db_session.refresh(user)
    assert user.last_login_at is not None


async def test_refresh_rotates_the_token(db_client, db_session, user):
    await login(db_client)
    old_refresh = db_client.cookies.get(REFRESH_COOKIE)
    old_access = db_client.cookies.get(ACCESS_COOKIE)

    response = await refresh(db_client)
    assert response.status_code == 200
    assert response.json()["email"] == "ravi@college.edu"
    new_refresh = db_client.cookies.get(REFRESH_COOKIE)
    assert new_refresh != old_refresh
    assert db_client.cookies.get(ACCESS_COOKIE) != old_access

    old_row = (
        await db_session.execute(
            select(RefreshToken).where(RefreshToken.token_hash == hash_token(old_refresh))
        )
    ).scalar_one()
    new_row = (
        await db_session.execute(
            select(RefreshToken).where(RefreshToken.token_hash == hash_token(new_refresh))
        )
    ).scalar_one()
    assert old_row.revoked_at is not None and old_row.replaced_by_id == new_row.id
    assert new_row.family_id == old_row.family_id and new_row.revoked_at is None
    assert (await db_client.get("/me")).status_code == 200


async def test_reused_refresh_token_revokes_the_whole_family(
    db_client, make_client, db_session, user
):
    await login(db_client)
    stolen = db_client.cookies.get(REFRESH_COOKIE)
    assert (await refresh(db_client)).status_code == 200  # the real user refreshes

    attacker = make_client()
    attacker.cookies.set(REFRESH_COOKIE, stolen, domain="test.local", path="/auth")
    attacker.cookies.set("csrf_token", "x", domain="test.local")
    reuse = await attacker.post("/auth/refresh", headers={"X-CSRF-Token": "x"})
    assert reuse.status_code == 401
    assert 'refresh_token=""' in cookie_headers(reuse)["refresh_token"]  # cookies cleared

    family = (await db_session.execute(select(RefreshToken))).scalars().all()
    assert family and all(t.revoked_at is not None for t in family)
    # The real user's newest token is dead too: both must log in again.
    assert (await refresh(db_client)).status_code == 401


async def test_expired_refresh_token_is_rejected(db_client, db_session, user):
    await login(db_client)
    row = (await db_session.execute(select(RefreshToken))).scalar_one()
    row.expires_at = utcnow() - dt.timedelta(seconds=1)
    await db_session.flush()
    assert (await refresh(db_client)).status_code == 401


async def test_refresh_without_cookie_is_401(db_client):
    db_client.cookies.set("csrf_token", "x", domain="test.local")
    response = await db_client.post("/auth/refresh", headers={"X-CSRF-Token": "x"})
    assert response.status_code == 401


async def test_unknown_refresh_token_is_401(db_client, user):
    await login(db_client)
    db_client.cookies.set(REFRESH_COOKIE, "made-up", domain="test.local", path="/auth")
    assert (await refresh(db_client)).status_code == 401


async def test_logout_revokes_the_session_and_clears_cookies(db_client, db_session, user):
    await login(db_client)
    refresh_token = db_client.cookies.get(REFRESH_COOKIE)
    response = await db_client.post("/auth/logout", headers=csrf(db_client))
    assert response.status_code == 204
    cleared = cookie_headers(response)
    assert set(cleared) == {"access_token", "refresh_token", "csrf_token"}
    assert all("Max-Age=0" in h for h in cleared.values())

    row = (
        await db_session.execute(
            select(RefreshToken).where(RefreshToken.token_hash == hash_token(refresh_token))
        )
    ).scalar_one()
    assert row.revoked_at is not None
    assert (await db_client.get("/me")).status_code == 401


async def test_logout_ends_only_this_device(db_client, make_client, db_session, settings, user):
    phone = await log_in(make_client(), db_session, settings, user)
    await login(db_client)
    await db_client.post("/auth/logout", headers=csrf(db_client))
    assert (await phone.get("/me")).status_code == 200
    assert (await phone.post("/auth/refresh", headers=csrf(phone))).status_code == 200


async def test_expired_access_token_is_401(db_client, settings, user):
    token = create_access_token(
        settings,
        user_id=user.id,
        workspace_id=user.workspace_id,
        session_version=user.session_version,
        expires_at=utcnow() - dt.timedelta(seconds=1),
    )
    db_client.cookies.set(ACCESS_COOKIE, token, domain="test.local")
    assert (await db_client.get("/me")).status_code == 401


async def test_tampered_access_token_is_401(db_client, user):
    await login(db_client)
    token = db_client.cookies.get(ACCESS_COOKIE)
    db_client.cookies.set(ACCESS_COOKIE, token[:-2] + "xx", domain="test.local")
    assert (await db_client.get("/me")).status_code == 401


async def test_deactivated_user_is_logged_out_at_once(db_client, db_session, user):
    await login(db_client)
    user.is_active = False
    await db_session.flush()
    assert (await db_client.get("/me")).status_code == 401
    assert (await refresh(db_client)).status_code == 401


async def test_old_access_token_dies_when_session_version_changes(db_client, db_session, user):
    await login(db_client)
    user.session_version += 1
    await db_session.flush()
    assert (await db_client.get("/me")).status_code == 401


async def test_a_login_that_races_a_password_reset_is_refused(db_session, settings):
    # 9C2 AC2: the login checked the OLD password; a reset committed before the session row
    # was made. Without the re-read the new session would survive the reset.
    import pytest
    from sqlalchemy import update

    from app.models import User
    from app.services.authentication.sessions import LoginRaced, start_session
    from tests.auth_helpers import make_active_user
    from tests.factories import make_workspace

    ws = await make_workspace(db_session)
    user = await make_active_user(db_session, ws)
    await db_session.execute(  # another request's reset (the ORM object doesn't see it)
        update(User)
        .where(User.id == user.id)
        .values(password_hash="$argon2id$new", session_version=User.session_version + 1)
        .execution_options(synchronize_session=False)
    )
    with pytest.raises(LoginRaced):
        await start_session(db_session, settings, user)
    fresh = await make_active_user(db_session, ws)
    assert (await start_session(db_session, settings, fresh)).session_id  # normal login works
