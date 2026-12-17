"""Coordinator replies by email (SPEC F1; 9C C9, TR9).

The API queues the email when staff answer. The Celery task records `email_sent_at` only
once the mail server took it. An hourly job queues again every answered escalation whose
email was never confirmed (Redis or SMTP was down): at most RETRY_LIMIT times each, and only
for replies 30 minutes to 3 days old (a fresh one may still be in the queue).
"""

import datetime as dt

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import Escalation, User
from app.services.mail import CeleryMailer, Mailer, escalation_answered_message

log = get_logger("app.escalation_mail")

RETRY_LIMIT = 3
QUEUE_GRACE = dt.timedelta(minutes=30)
GIVE_UP_AFTER = dt.timedelta(days=3)


async def retry_unsent(
    session: AsyncSession,
    settings: Settings,
    *,
    mailer: Mailer | None = None,
    redis: Redis | None = None,
    now: dt.datetime | None = None,
) -> int:
    now = now or utcnow()
    mailer = mailer or CeleryMailer()
    own_redis = redis is None
    redis = redis or Redis.from_url(settings.REDIS_URL)
    queued = 0
    try:
        rows = await session.execute(
            select(Escalation, User.email)
            .join(User, User.id == Escalation.user_id)
            .where(
                Escalation.status == "answered",
                Escalation.email_sent_at.is_(None),
                Escalation.answered_at < now - QUEUE_GRACE,
                Escalation.answered_at > now - GIVE_UP_AFTER,
                User.is_guest.is_(False),
            )
            .order_by(Escalation.answered_at)
            .limit(200)
        )
        for escalation, email in rows.all():
            key = f"esc-mail-retry:{escalation.id}"
            if int(await redis.incr(key)) > RETRY_LIMIT:
                continue
            await redis.expire(key, int(GIVE_UP_AFTER.total_seconds()))
            message = escalation_answered_message(
                settings, email, escalation.question, escalation.answer or ""
            )
            try:
                sent = await mailer.send(message, escalation_id=str(escalation.id))
            except Exception:  # still down: next hour
                log.warning("escalation_email_retry_failed", escalation_id=str(escalation.id))
                continue
            if sent:
                escalation.email_sent_at = utcnow()
            queued += 1
        await session.commit()
    finally:
        if own_redis:
            await redis.aclose()
    if queued:
        log.info("escalation_emails_retried", count=queued)
    return queued
