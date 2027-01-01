"""SPEC A8: one click gives a 2-hour guest session in the public demo workspace;
guests may only ask; guest sessions are limited per IP."""

import datetime as dt

import pytest
from sqlalchemy import select

from app.core import ratelimit
from app.core.security import utcnow
from app.models import RefreshToken, User
from tests.auth_helpers import csrf, log_in, make_guest
from tests.factories import make_workspace


@pytest.fixture
async def demo(db_session, settings):
    return await make_workspace(
        db_session, slug=settings.DEMO_WORKSPACE_SLUG, name="AskDesk Demo", is_demo=True
    )


async def test_one_click_gives_a_two_hour_guest_session(db_client, db_session, demo):
    response = await db_client.post("/auth/guest")
    assert response.status_code == 201
    body = response.json()
    assert body["is_guest"] is True and body["role"] == "member"
    assert body["workspace"]["is_demo"] is True and body["workspace"]["slug"] == demo.slug
    left = dt.datetime.fromisoformat(body["guest_expires_at"]) - utcnow()
    assert dt.timedelta(minutes=119) < left <= dt.timedelta(minutes=120)

    me = await db_client.get("/me")
    assert me.status_code == 200 and me.json()["is_guest"] is True

    guest = (await db_session.execute(select(User).where(User.is_guest))).scalar_one()
    assert guest.password_hash is None and guest.workspace_id == demo.id
    token = (await db_session.execute(select(RefreshToken))).scalar_one()
    assert token.expires_at <= guest.created_at + dt.timedelta(minutes=120)


async def test_guest_session_ends_after_two_hours(db_client, db_session, settings, demo):
    guest = await make_guest(db_session, demo, age_minutes=119)
    await log_in(db_client, db_session, settings, guest)
    assert (await db_client.get("/me")).status_code == 200
    # Two minutes later (the browser still holds the cookies):
    guest.created_at = utcnow() - dt.timedelta(minutes=121)
    await db_session.flush()
    assert (await db_client.get("/me")).status_code == 401
    assert (await db_client.post("/auth/refresh", headers=csrf(db_client))).status_code == 401


async def test_guest_refresh_never_goes_past_two_hours(db_client, db_session, settings, demo):
    guest = await make_guest(db_session, demo, age_minutes=100)
    await log_in(db_client, db_session, settings, guest)
    response = await db_client.post("/auth/refresh", headers=csrf(db_client))
    assert response.status_code == 200
    newest = (
        await db_session.execute(select(RefreshToken).where(RefreshToken.revoked_at.is_(None)))
    ).scalar_one()
    assert newest.expires_at <= guest.created_at + dt.timedelta(minutes=120)


@pytest.mark.parametrize("path", ["/admin/users", "/admin/audit-logs"])
async def test_guests_cannot_use_staff_or_admin_pages(db_client, demo, path):
    await db_client.post("/auth/guest")
    assert (await db_client.get(path)).status_code == 403


async def test_guests_cannot_log_in_with_a_password(db_client, db_session, demo):
    guest = await make_guest(db_session, demo)
    response = await db_client.post(
        f"/w/{demo.slug}/auth/login", json={"email": guest.email, "password": "anything-at-all"}
    )
    assert response.status_code == 401


async def test_guest_sessions_are_limited_per_ip(db_client, demo, settings):
    for _ in range(settings.GUEST_SESSIONS_PER_IP_PER_HOUR):
        assert (await db_client.post("/auth/guest")).status_code == 201
    blocked = await db_client.post("/auth/guest")
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(1, "wait a moment"), (60, "wait a moment"), (61, "about 2 minutes"), (1319, "22 minutes")],
)
def test_the_limit_message_says_how_long_to_wait(seconds, text):
    assert text in ratelimit.wait_message(seconds)


async def test_no_demo_workspace_means_no_guest(db_client, db_session):
    await make_workspace(db_session, slug="cse", email_domain="college.edu")  # not a demo
    response = await db_client.post("/auth/guest")
    assert response.status_code == 404


async def test_a_workspace_named_demo_that_is_not_a_demo_gives_no_guest(
    db_client, db_session, settings
):
    await make_workspace(db_session, slug=settings.DEMO_WORKSPACE_SLUG, is_demo=False)
    assert (await db_client.post("/auth/guest")).status_code == 404


async def test_guest_can_log_out(db_client, demo):
    await db_client.post("/auth/guest")
    assert (await db_client.post("/auth/logout", headers=csrf(db_client))).status_code == 204
    assert (await db_client.get("/me")).status_code == 401
