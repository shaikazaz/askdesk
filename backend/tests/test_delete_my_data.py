"""SPEC I4: DELETE /me and DELETE /admin/users/{id}/data (re-auth, SPEC A14; audit, A9)."""

import datetime as dt
import secrets

import pytest
from sqlalchemy import func, select, update

from app.core.security import utcnow
from app.models import (
    AuditLog,
    BackupCode,
    Conversation,
    Document,
    EmailToken,
    Escalation,
    Feedback,
    Message,
    RefreshToken,
    User,
    UserSession,
    VerifiedAnswer,
)
from app.services.authentication.sessions import REFRESH_COOKIE, start_session
from tests.auth_helpers import PASSWORD, csrf, log_in, make_active_user, make_guest
from tests.factories import make_answer, make_document, make_workspace


async def count(session, model, *where) -> int:
    return int(await session.scalar(select(func.count()).select_from(model).where(*where)))


async def give_data(session, settings, ws, user) -> dict:
    """One of everything a person leaves behind."""
    answer = await make_answer(session, ws, user)
    session.add(Feedback(workspace_id=ws.id, message_id=answer.id, user_id=user.id, rating="up"))
    session.add(Escalation(workspace_id=ws.id, user_id=user.id, question="Elective change?"))
    session.add(BackupCode(workspace_id=ws.id, user_id=user.id, code_hash="x" * 60))
    session.add(
        EmailToken(
            workspace_id=ws.id,
            user_id=user.id,
            purpose="reset_password",
            token_hash=secrets.token_hex(32),
            expires_at=utcnow() + dt.timedelta(minutes=30),
        )
    )
    await start_session(session, settings, user)  # a second device
    await session.flush()
    return {"answer": answer}


PERSONAL = {
    "conversations": (Conversation, Conversation.user_id),
    "feedback": (Feedback, Feedback.user_id),
    "escalations": (Escalation, Escalation.user_id),
    "backup_codes": (BackupCode, BackupCode.user_id),
    "email_tokens": (EmailToken, EmailToken.user_id),
    "device_sessions": (UserSession, UserSession.user_id),
    "refresh_tokens": (RefreshToken, RefreshToken.user_id),
    "users": (User, User.id),
}


async def leftovers(session, user_id) -> dict[str, int]:
    return {name: await count(session, m, col == user_id) for name, (m, col) in PERSONAL.items()}


@pytest.fixture
async def world(db_session, settings):
    ws = await make_workspace(db_session, slug="forget", email_domain="forget.edu")
    other_ws = await make_workspace(db_session, slug="forget-other", email_domain="other.edu")
    member = await make_active_user(db_session, ws, two_factor=True)  # 2FA on, then gone
    neighbour = await make_active_user(db_session, ws)
    stranger = await make_active_user(db_session, other_ws)
    admin = await make_active_user(db_session, ws, role="admin")
    w = {"ws": ws, "member": member, "neighbour": neighbour, "stranger": stranger, "admin": admin}
    for name in ("member", "neighbour", "stranger"):
        target_ws = other_ws if name == "stranger" else ws
        w[f"data_{name}"] = await give_data(db_session, settings, target_ws, w[name])
    # An earlier audit row about the member that holds their email (an admin 2FA reset).
    db_session.add(
        AuditLog(
            workspace_id=ws.id,
            actor_user_id=admin.id,
            action="2fa_reset",
            target_type="user",
            target_id=member.id,
            details={"email": member.email, "sessions_ended": 1},
        )
    )
    await db_session.flush()
    return w


async def test_delete_me_removes_everything_personal(
    db_client, db_session, settings, world, outbox
):
    member = world["member"]
    await log_in(db_client, db_session, settings, member)
    member_id, email = member.id, member.email
    messages_before = await count(
        db_session,
        Message,
        Message.conversation_id == world["data_member"]["answer"].conversation_id,
    )
    assert messages_before == 2
    response = await db_client.delete("/me", headers=csrf(db_client))
    assert response.status_code == 204, response.text
    assert set(await leftovers(db_session, member_id)) == set(PERSONAL)
    assert all(n == 0 for n in (await leftovers(db_session, member_id)).values())
    assert (
        await count(
            db_session,
            Message,
            Message.conversation_id == world["data_member"]["answer"].conversation_id,
        )
        == 0
    )
    # the browser's cookies are cleared
    assert any(
        "access_token=" in h and "Max-Age=0" in h for h in response.headers.get_list("set-cookie")
    )
    # one confirmation email, to the address that is now gone
    sent = [m for m in outbox if m.to == email]
    assert len(sent) == 1 and "deleted" in sent[0].subject


async def test_other_users_and_workspaces_are_untouched(db_client, db_session, settings, world):
    await log_in(db_client, db_session, settings, world["member"])
    assert (await db_client.delete("/me", headers=csrf(db_client))).status_code == 204
    for name in ("neighbour", "stranger"):
        left = await leftovers(db_session, world[name].id)
        assert all(n >= 1 for n in left.values()), (name, left)


async def test_without_a_recent_reauth_it_is_403_and_nothing_goes(
    db_client, db_session, settings, world
):
    member = world["member"]
    await log_in(db_client, db_session, settings, member)
    await db_session.execute(
        update(UserSession)
        .where(UserSession.user_id == member.id)
        .values(reauth_at=utcnow() - dt.timedelta(minutes=settings.REAUTH_MINUTES + 1))
    )
    response = await db_client.delete("/me", headers=csrf(db_client))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "reauth_required"
    assert (await leftovers(db_session, member.id))["users"] == 1


async def test_the_last_admin_cant_delete_themselves(db_client, db_session, settings, world):
    admin = world["admin"]
    await log_in(db_client, db_session, settings, admin)
    response = await db_client.delete("/me", headers=csrf(db_client))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "last_admin"
    assert await count(db_session, User, User.id == admin.id) == 1
    # with a second admin it works
    await make_active_user(db_session, world["ws"], role="admin")
    assert (await db_client.delete("/me", headers=csrf(db_client))).status_code == 204


async def test_deleted_user_cant_log_in_and_old_tokens_are_refused(
    db_client, make_client, db_session, settings, world
):
    member = world["member"]
    member.totp_secret_enc = None  # members log in with the password only
    member.totp_enabled_at = None
    await db_session.flush()
    other_device = await log_in(make_client(), db_session, settings, member)
    old_refresh = other_device.cookies.get(REFRESH_COOKIE)
    await log_in(db_client, db_session, settings, member)
    assert (await db_client.delete("/me", headers=csrf(db_client))).status_code == 204
    # every device is logged out at once
    assert (await other_device.get("/me")).status_code == 401
    assert old_refresh
    refreshed = await other_device.post("/auth/refresh", headers=csrf(other_device))
    assert refreshed.status_code == 401
    login = await make_client().post(
        f"/w/{world['ws'].slug}/auth/login", json={"email": member.email, "password": PASSWORD}
    )
    assert login.status_code == 401


async def test_audit_keeps_actions_but_no_email(db_client, db_session, settings, world):
    member = world["member"]
    member_id, email = member.id, member.email
    await log_in(db_client, db_session, settings, member)
    assert (await db_client.delete("/me", headers=csrf(db_client))).status_code == 204
    rows = (await db_session.scalars(select(AuditLog).where(AuditLog.target_id == member_id))).all()
    actions = sorted(r.action for r in rows)
    assert actions == ["2fa_reset", "data_deletion"]
    for row in rows:
        assert email not in str(row.details)
    deletion = next(r for r in rows if r.action == "data_deletion")
    assert deletion.actor_user_id is None  # "deleted user"
    assert deletion.details["by"] == "self"
    assert deletion.details["deleted"]["conversations"] == 1


async def test_staff_content_stays_as_deleted_user(db_client, db_session, settings, world):
    ws = world["ws"]
    staff = await make_active_user(db_session, ws, role="staff")
    doc = await make_document(
        db_session, ws, status="published", doc_date=dt.date(2026, 7, 1), uploaded_by=staff.id
    )
    answered = Escalation(
        workspace_id=ws.id,
        user_id=world["neighbour"].id,
        question="Hostel?",
        status="answered",
        answer="Yes, from June.",
        answered_by=staff.id,
        answered_at=utcnow(),
    )
    verified = VerifiedAnswer(workspace_id=ws.id, question="Q?", answer="A.", proposed_by=staff.id)
    db_session.add_all([answered, verified])
    await db_session.flush()
    await log_in(db_client, db_session, settings, staff)
    assert (await db_client.delete("/me", headers=csrf(db_client))).status_code == 204
    for obj in (doc, answered, verified):
        await db_session.refresh(obj)
    assert doc.uploaded_by is None and doc.status == "published"
    assert answered.answered_by is None and answered.answer == "Yes, from June."
    assert verified.proposed_by is None
    assert await count(db_session, Document, Document.id == doc.id) == 1


async def test_guests_cant_use_it(db_client, db_session, settings):
    demo = await make_workspace(db_session, slug=settings.DEMO_WORKSPACE_SLUG, is_demo=True)
    guest = await make_guest(db_session, demo)
    await log_in(db_client, db_session, settings, guest)
    assert (await db_client.delete("/me", headers=csrf(db_client))).status_code == 403


# --- admin: DELETE /admin/users/{id}/data --------------------------------------------------


async def test_admin_deletes_a_users_data(db_client, db_session, settings, world, outbox):
    member, admin = world["member"], world["admin"]
    member_id, email = member.id, member.email
    await log_in(db_client, db_session, settings, admin)
    response = await db_client.delete(f"/admin/users/{member_id}/data", headers=csrf(db_client))
    assert response.status_code == 204, response.text
    assert all(n == 0 for n in (await leftovers(db_session, member_id)).values())
    row = await db_session.scalar(
        select(AuditLog).where(AuditLog.action == "data_deletion", AuditLog.target_id == member_id)
    )
    assert row.actor_user_id == admin.id and row.details["by"] == "admin"
    assert [m.to for m in outbox if "deleted" in m.subject] == [email]
    assert (await db_client.get("/me")).status_code == 200  # the admin stays logged in


async def test_admin_cant_delete_the_last_admin_or_need_reauth(
    db_client, db_session, settings, world
):
    admin = world["admin"]
    await log_in(db_client, db_session, settings, admin)
    response = await db_client.delete(f"/admin/users/{admin.id}/data", headers=csrf(db_client))
    assert response.status_code == 409
    await db_session.execute(
        update(UserSession)
        .where(UserSession.user_id == admin.id)
        .values(reauth_at=utcnow() - dt.timedelta(hours=1))
    )
    member = world["member"]
    response = await db_client.delete(f"/admin/users/{member.id}/data", headers=csrf(db_client))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "reauth_required"
    assert await count(db_session, User, User.id == member.id) == 1


async def test_staff_and_members_cant_delete_others(db_client, db_session, settings, world):
    staff = await make_active_user(db_session, world["ws"], role="staff")
    await log_in(db_client, db_session, settings, staff)
    response = await db_client.delete(
        f"/admin/users/{world['member'].id}/data", headers=csrf(db_client)
    )
    assert response.status_code == 403
    assert await count(db_session, User, User.id == world["member"].id) == 1
