"""SPEC A1 / I1: every table has workspace_id; data from another workspace returns 404,
exactly like data that does not exist (IDOR tests)."""

import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from app.core.security import create_access_token, utcnow
from app.models import AuditLog, Base
from app.services.authentication.sessions import ACCESS_COOKIE
from tests.auth_helpers import PASSWORD, csrf, log_in, make_active_user
from tests.factories import make_workspace


def test_every_table_except_workspaces_has_workspace_id():
    for table in Base.metadata.sorted_tables:
        if table.name == "workspaces":
            continue
        assert "workspace_id" in table.c, f"{table.name} has no workspace_id"
        assert not table.c.workspace_id.nullable, f"{table.name}.workspace_id can be NULL"


@pytest.fixture
async def world(db_session):
    a = await make_workspace(db_session, slug="ws-a", email_domain="a.edu")
    b = await make_workspace(db_session, slug="ws-b", email_domain="b.edu")
    return {
        "a": a,
        "b": b,
        "admin_a": await make_active_user(db_session, a, role="admin"),
        "admin_b": await make_active_user(db_session, b, role="admin"),
        "member_b": await make_active_user(db_session, b, email="bob@b.edu"),
    }


@pytest.fixture
async def as_admin_a(db_client, db_session, settings, world):
    return await log_in(db_client, db_session, settings, world["admin_a"])


async def test_changing_a_user_of_another_workspace_is_404(as_admin_a, db_session, world):
    member_b = world["member_b"]
    other = await as_admin_a.patch(
        f"/admin/users/{member_b.id}", json={"role": "admin"}, headers=csrf(as_admin_a)
    )
    missing = await as_admin_a.patch(
        f"/admin/users/{uuid.uuid4()}", json={"role": "admin"}, headers=csrf(as_admin_a)
    )
    assert other.status_code == missing.status_code == 404
    # Same answer as "does not exist": nothing reveals that the user is real.
    assert {k: v for k, v in other.json()["error"].items() if k != "request_id"} == {
        k: v for k, v in missing.json()["error"].items() if k != "request_id"
    }
    await db_session.refresh(member_b)
    assert member_b.role == "member"
    assert (await db_session.execute(select(AuditLog))).first() is None


async def test_user_list_shows_only_own_workspace(as_admin_a, world):
    ids = {u["id"] for u in (await as_admin_a.get("/admin/users")).json()}
    assert ids == {str(world["admin_a"].id)}


async def test_audit_log_shows_only_own_workspace(as_admin_a, db_session, world):
    db_session.add(AuditLog(workspace_id=world["b"].id, action="publish", target_type="document"))
    await db_session.flush()
    assert (await as_admin_a.get("/admin/audit-logs")).json() == []


async def test_credentials_only_work_in_their_own_workspace(db_client, world):
    wrong_ws = await db_client.post(
        "/w/ws-a/auth/login", json={"email": "bob@b.edu", "password": PASSWORD}
    )
    assert wrong_ws.status_code == 401
    right_ws = await db_client.post(
        "/w/ws-b/auth/login", json={"email": "bob@b.edu", "password": PASSWORD}
    )
    assert right_ws.status_code == 200
    assert right_ws.json()["workspace"]["slug"] == "ws-b"


async def test_token_claiming_another_workspace_is_rejected(db_client, settings, world):
    member_b = world["member_b"]
    forged = create_access_token(
        settings,
        user_id=member_b.id,
        workspace_id=world["a"].id,  # signed correctly, but the user is not in workspace A
        session_version=member_b.session_version,
        expires_at=utcnow() + dt.timedelta(minutes=5),
    )
    db_client.cookies.set(ACCESS_COOKIE, forged, domain="test.local")
    assert (await db_client.get("/me")).status_code == 401


async def test_admin_of_b_cannot_be_reached_from_a(as_admin_a, db_session, world):
    response = await as_admin_a.patch(
        f"/admin/users/{world['admin_b'].id}", json={"role": "member"}, headers=csrf(as_admin_a)
    )
    assert response.status_code == 404
    await db_session.refresh(world["admin_b"])
    assert world["admin_b"].role == "admin"
