"""Delete a user's data (SPEC I4, A9, A14): DELETE /me and DELETE /admin/users/{id}/data.

Deleted: conversations, messages, feedback, escalations they asked, device sessions and
refresh tokens, backup codes, email tokens, the 2FA secret, the device ids, and the user row
itself. The database does it: every foreign key to users is ON DELETE CASCADE for the
person's own data and ON DELETE SET NULL for content they made as staff (documents,
verified answers, staff answers, approvals, glossary terms), which stays and is shown as
"Deleted user". Audit rows keep their action; their actor becomes empty (SET NULL) and any
"email" in their details is removed. The confirmation email is queued BEFORE the address is
deleted. The last admin of a workspace can't be deleted (409).
"""

import uuid

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.models import (
    AuditLog,
    BackupCode,
    Conversation,
    EmailToken,
    Escalation,
    Feedback,
    Message,
    RefreshToken,
    User,
    UserSession,
    Workspace,
)
from app.services import audit, mail

log = get_logger("app.data_deletion")

LAST_ADMIN = "A workspace needs at least one admin. Make someone else admin first."


async def _count(session: AsyncSession, model, *where) -> int:
    return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def counts_for(session: AsyncSession, user: User) -> dict[str, int]:
    uid = user.id
    return {
        "conversations": await _count(session, Conversation, Conversation.user_id == uid),
        "messages": await _count(
            session,
            Message,
            Message.conversation_id.in_(select(Conversation.id).where(Conversation.user_id == uid)),
        ),
        "feedback": await _count(session, Feedback, Feedback.user_id == uid),
        "escalations": await _count(session, Escalation, Escalation.user_id == uid),
        "device_sessions": await _count(session, UserSession, UserSession.user_id == uid),
        "refresh_tokens": await _count(session, RefreshToken, RefreshToken.user_id == uid),
        "backup_codes": await _count(session, BackupCode, BackupCode.user_id == uid),
        "email_tokens": await _count(session, EmailToken, EmailToken.user_id == uid),
    }


async def lock_target(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> User | None:
    """The workspace row is locked first (like role changes), so two admins deleting each
    other at once can't leave a workspace without an admin."""
    await session.execute(
        select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
    )
    return (
        await session.execute(
            select(User)
            .where(User.id == user_id, User.workspace_id == workspace_id, User.is_guest.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def delete_user_data(
    session: AsyncSession,
    settings: Settings,
    mailer: mail.Mailer,
    *,
    target: User,
    actor: User | None,
    by: str,
) -> dict[str, int]:
    """Delete everything listed above and commit. `target` must be locked (lock_target)."""
    if target.role == "admin" and target.is_active:  # 9C2 AC7: an inactive admin may go
        admins = await _count(
            session,
            User,
            User.workspace_id == target.workspace_id,
            User.role == "admin",
            User.is_active.is_(True),
            User.is_guest.is_(False),
        )
        if admins <= 1:
            raise AppError(409, "last_admin", LAST_ADMIN)
    deleted = await counts_for(session, target)
    workspace = await session.get(Workspace, target.workspace_id)
    # The confirmation goes out while we still know the address.
    await mailer.send(mail.data_deleted_message(settings, target.email, workspace.name, by=by))
    # Audit rows about or by this person: keep the action, drop the email.
    await session.execute(
        update(AuditLog)
        .where(
            AuditLog.workspace_id == target.workspace_id,
            or_(AuditLog.target_id == target.id, AuditLog.actor_user_id == target.id),
        )
        .values(details=AuditLog.details.op("-")("email"))
        .execution_options(synchronize_session=False)
    )
    audit.record(
        session,
        workspace_id=target.workspace_id,
        # self-deletion: the actor is the deleted user, so it becomes empty below
        actor_user_id=actor.id if actor is not None and actor.id != target.id else None,
        action="data_deletion",
        target_type="user",
        target_id=target.id,
        details={"by": by, "deleted": deleted},
    )
    await session.delete(target)
    await session.commit()
    log.info("user_data_deleted", by=by, **deleted)
    return deleted
