"""SPEC A9: audit log for publish, replace, unpublish, delete, approve, role change and
data deletion."""

import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from app.models import AuditLog
from app.services import audit
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_workspace


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse", email_domain="college.edu")


def test_spec_actions_are_all_allowed():  # A9 + F2
    assert set(audit.AUDIT_ACTIONS) == {
        "publish",
        "replace",
        "unpublish",
        "delete",
        "approve",
        "role_change",
        "data_deletion",
        # SPEC F2: the verified-answer review trail
        "propose",
        "reject",
        "edit",
        "archive",
        "knowledge_gap",
        "feature_flag",
        # SPEC D8, D9: glossary changes and reprocessing a published document
        "glossary_add",
        "glossary_edit",
        "glossary_delete",
        "reprocess_published",
        "reprocess_published_result",  # 9C2 DO11
        "workspace_settings_changed",  # 9E E1
        "amends_changed",  # D84
        # SPEC A10-A15: login security
        "password_change",
        "session_revoked",
        "sessions_revoked_others",
        "2fa_enabled",
        "2fa_disabled",
        "2fa_reset",
        "backup_codes_regenerated",
        "backup_code_used",
        "reauth",
        "retention_run",  # SPEC I4
    }


async def test_unknown_action_is_refused(db_session, ws):
    with pytest.raises(ValueError, match="unknown audit action"):
        audit.record(
            db_session,
            workspace_id=ws.id,
            actor_user_id=None,
            action="hack",
            target_type="user",
            target_id=None,
        )


async def test_record_is_part_of_the_callers_transaction(db_session, ws):
    nested = await db_session.begin_nested()
    audit.record(
        db_session,
        workspace_id=ws.id,
        actor_user_id=None,
        action="publish",
        target_type="document",
        target_id=uuid.uuid4(),
    )
    await nested.rollback()  # the action failed: its log row goes too
    assert (await db_session.execute(select(AuditLog))).first() is None


async def test_admin_reads_the_audit_log(db_client, db_session, settings, ws):
    admin = await make_active_user(db_session, ws, role="admin")
    member = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, admin)
    await db_client.patch(
        f"/admin/users/{member.id}", json={"role": "staff"}, headers=csrf(db_client)
    )

    response = await db_client.get("/admin/audit-logs")
    assert response.status_code == 200
    [entry] = response.json()
    assert entry["action"] == "role_change"
    assert entry["target_id"] == str(member.id)
    assert entry["actor_user_id"] == str(admin.id)
    assert entry["details"] == {"from": "member", "to": "staff"}


async def test_failed_action_writes_no_audit_row(db_client, db_session, settings, ws):
    admin = await make_active_user(db_session, ws, role="admin")
    await log_in(db_client, db_session, settings, admin)
    response = await db_client.patch(
        f"/admin/users/{admin.id}", json={"role": "member"}, headers=csrf(db_client)
    )
    assert response.status_code == 409  # last admin
    assert (await db_client.get("/admin/audit-logs")).json() == []


async def test_audit_log_is_newest_first_and_paged(db_client, db_session, settings, ws):
    admin = await make_active_user(db_session, ws, role="admin")
    for i in range(3):
        db_session.add(
            AuditLog(
                workspace_id=ws.id,
                action="publish",
                target_type="document",
                details={"n": i},
                created_at=dt.datetime(2026, 1, 1 + i, tzinfo=dt.UTC),
            )
        )
    await db_session.flush()
    await log_in(db_client, db_session, settings, admin)
    response = await db_client.get("/admin/audit-logs", params={"limit": 2})
    assert [e["details"]["n"] for e in response.json()] == [2, 1]
    response = await db_client.get("/admin/audit-logs", params={"limit": 2, "offset": 2})
    assert [e["details"]["n"] for e in response.json()] == [0]
