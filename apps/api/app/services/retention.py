"""Data retention (SPEC I4): old personal data is deleted on a schedule (Celery Beat).

Daily (03:00 Asia/Kolkata), per workspace:
- messages older than RETENTION_DAYS (180), their feedback, and conversations left empty;
- escalations answered more than RETENTION_DAYS ago (open ones stay in the staff queue);
- ended (expired or logged-out) device sessions and refresh tokens older than 30 days;
- used or expired email tokens (confirm email, reset password) older than 7 days;
- audit log rows older than AUDIT_RETENTION_DAYS (365).
Hourly: guest users whose 2-hour demo session ended more than 24 hours ago, with their
conversations, messages and feedback (the database cascades from the user row).

Never touched: documents, chunks, verified answers, the glossary, review batches (staff
grades), real (non-guest) user accounts. A 2FA "pending" login step lives only in Redis
and expires by itself after 5 minutes, so nothing is stored to clean up.

Idempotent and batched (RETENTION_BATCH_SIZE rows per transaction): a second run deletes
nothing; a crash halfway loses nothing that wasn't due. Only counts are logged.
"""

import datetime as dt
import uuid
from dataclasses import dataclass, field

from sqlalchemy import ColumnElement, and_, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.models import (
    AuditLog,
    Conversation,
    Document,
    EmailToken,
    Escalation,
    Feedback,
    Message,
    RefreshToken,
    User,
    UserSession,
    Workspace,
)
from app.services import audit

log = get_logger("app.retention")

DAILY = "daily"
GUESTS = "guests"


@dataclass
class Counts:
    """Rows deleted (or that would be deleted) in one workspace."""

    workspace_id: uuid.UUID
    slug: str
    rows: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.rows.values())


async def _delete(
    session: AsyncSession,
    model,
    where: list[ColumnElement[bool]],
    *,
    batch: int,
    dry_run: bool,
) -> int:
    """Count (dry run) or delete the matching rows, `batch` rows per transaction."""
    if dry_run:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)))
    total = 0
    while True:
        ids = select(model.id).where(*where).limit(batch).scalar_subquery()
        result = await session.execute(
            delete(model).where(model.id.in_(ids)).execution_options(synchronize_session=False)
        )
        total += result.rowcount or 0
        await session.commit()
        if (result.rowcount or 0) < batch:
            return total


async def _workspaces(session: AsyncSession) -> list[Workspace]:
    return list((await session.scalars(select(Workspace).order_by(Workspace.slug))).all())


async def daily(
    session: AsyncSession, settings: Settings, now: dt.datetime, *, dry_run: bool = False
) -> list[Counts]:
    """The daily job for every workspace. Writes one "retention_run" audit row per workspace
    (not in a dry run)."""
    data_cutoff = now - dt.timedelta(days=settings.RETENTION_DAYS)
    stale_cutoff = now - dt.timedelta(days=2 * settings.RETENTION_DAYS)
    session_cutoff = now - dt.timedelta(days=settings.SESSION_RETENTION_DAYS)
    token_cutoff = now - dt.timedelta(days=settings.TOKEN_RETENTION_DAYS)
    audit_cutoff = now - dt.timedelta(days=settings.AUDIT_RETENTION_DAYS)
    batch = settings.RETENTION_BATCH_SIZE
    out = []
    for ws in await _workspaces(session):
        wid = ws.id
        old_messages = select(Message.id).where(
            Message.workspace_id == wid, Message.created_at < data_cutoff
        )
        steps: list[tuple[str, object, list[ColumnElement[bool]]]] = [
            (
                "feedback",
                Feedback,
                [
                    Feedback.workspace_id == wid,
                    or_(Feedback.updated_at < data_cutoff, Feedback.message_id.in_(old_messages)),
                ],
            ),
            (
                "messages",
                Message,
                [Message.workspace_id == wid, Message.created_at < data_cutoff],
            ),
            (
                "conversations",
                Conversation,
                [
                    Conversation.workspace_id == wid,
                    Conversation.created_at < data_cutoff,
                    # in a dry run the old messages still exist: count those that will be empty
                    ~exists().where(
                        Message.conversation_id == Conversation.id,
                        Message.created_at >= data_cutoff,
                    ),
                ],
            ),
            (
                "escalations",
                Escalation,
                [
                    Escalation.workspace_id == wid,
                    or_(
                        and_(Escalation.status == "answered", Escalation.answered_at < data_cutoff),
                        # 9C P7: open / in-progress ones nobody touched for 2 x RETENTION_DAYS
                        and_(
                            Escalation.status != "answered",
                            func.coalesce(Escalation.taken_at, Escalation.created_at)
                            < stale_cutoff,
                        ),
                    ),
                ],
            ),
            (
                "device_sessions",
                UserSession,
                [
                    UserSession.workspace_id == wid,
                    or_(
                        UserSession.revoked_at < session_cutoff,
                        UserSession.expires_at < session_cutoff,
                    ),
                ],
            ),
            (
                "refresh_tokens",
                RefreshToken,
                [
                    RefreshToken.workspace_id == wid,
                    or_(
                        RefreshToken.revoked_at < session_cutoff,
                        RefreshToken.expires_at < session_cutoff,
                    ),
                ],
            ),
            (
                "email_tokens",
                EmailToken,
                [
                    EmailToken.workspace_id == wid,
                    or_(EmailToken.used_at < token_cutoff, EmailToken.expires_at < token_cutoff),
                ],
            ),
            (
                "audit_logs",
                AuditLog,
                [AuditLog.workspace_id == wid, AuditLog.created_at < audit_cutoff],
            ),
        ]
        counts = Counts(wid, ws.slug)
        for name, model, where in steps:
            counts.rows[name] = await _delete(session, model, where, batch=batch, dry_run=dry_run)
        out.append(counts)
        if not dry_run:
            _audit(session, counts, DAILY, settings)
            await session.commit()
        log.info("retention_daily", workspace=ws.slug, dry_run=dry_run, **counts.rows)
    return out


ORPHAN_MIN_AGE = dt.timedelta(hours=1)  # an upload in progress saves the file first


async def orphan_files(
    session: AsyncSession, storage, now: dt.datetime, *, dry_run: bool = False
) -> int:
    """9C P10: files on disk whose document row no longer exists (a delete whose file
    removal failed, or an interrupted upload) are deleted by the daily job. Files younger than
    an hour are left alone: an upload writes the file before its row is committed."""
    keys = set((await session.scalars(select(Document.storage_key))).all())
    oldest = (now - ORPHAN_MIN_AGE).timestamp()
    removed = 0
    for folder, name, mtime in storage.stored_files():
        if name in keys or mtime >= oldest:
            continue
        removed += 1
        if not dry_run:
            try:
                storage.delete_stored(folder, name)
            except OSError:
                log.warning("orphan_file_delete_failed")  # tried again tomorrow
                removed -= 1
    if removed:
        log.info("retention_orphan_files", count=removed, dry_run=dry_run)
    return removed


def guest_cutoff(settings: Settings, now: dt.datetime) -> dt.datetime:
    """Guests created before this moment ended their session more than 24 hours ago."""
    return now - dt.timedelta(
        minutes=settings.GUEST_SESSION_MINUTES, hours=settings.GUEST_RETENTION_HOURS
    )


async def guests(
    session: AsyncSession, settings: Settings, now: dt.datetime, *, dry_run: bool = False
) -> list[Counts]:
    """The hourly guest cleanup. An audit row only when something was deleted (hourly)."""
    cutoff = guest_cutoff(settings, now)
    out = []
    for ws in await _workspaces(session):
        old_guests = select(User.id).where(
            User.workspace_id == ws.id, User.is_guest.is_(True), User.created_at < cutoff
        )
        counts = Counts(ws.id, ws.slug)
        # Counted first: the database deletes them with the user row (ON DELETE CASCADE).
        for name, model, owner in (
            ("feedback", Feedback, Feedback.user_id),
            ("conversations", Conversation, Conversation.user_id),
        ):
            counts.rows[name] = int(
                await session.scalar(
                    select(func.count()).select_from(model).where(owner.in_(old_guests))
                )
            )
        counts.rows["messages"] = int(
            await session.scalar(
                select(func.count())
                .select_from(Message)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(Conversation.user_id.in_(old_guests))
            )
        )
        counts.rows["guests"] = await _delete(
            session,
            User,
            [User.workspace_id == ws.id, User.is_guest.is_(True), User.created_at < cutoff],
            batch=settings.RETENTION_BATCH_SIZE,
            dry_run=dry_run,
        )
        out.append(counts)
        if not dry_run and counts.total:
            _audit(session, counts, GUESTS, settings)
            await session.commit()
        if counts.total:
            log.info("retention_guests", workspace=ws.slug, dry_run=dry_run, **counts.rows)
    return out


def _audit(session: AsyncSession, counts: Counts, job: str, settings: Settings) -> None:
    audit.record(
        session,
        workspace_id=counts.workspace_id,
        actor_user_id=None,
        action="retention_run",
        target_type="workspace",
        target_id=counts.workspace_id,
        details={
            "job": job,
            "deleted": counts.rows,
            "retention_days": settings.RETENTION_DAYS,
            "audit_retention_days": settings.AUDIT_RETENTION_DAYS,
            "guest_retention_hours": settings.GUEST_RETENTION_HOURS,
        },
    )
