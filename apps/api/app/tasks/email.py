"""Celery task that sends one email (SPEC A2, A5). The API only queues it, so a slow
mail server never slows down a request."""

import asyncio
import uuid

from app.core.config import get_settings
from app.core.logging import get_logger
from app.providers.base import EmailMessage
from app.providers.factory import get_email_sender
from app.worker import celery_app

log = get_logger("app.tasks.email")


def mask_email(address: str) -> str:
    """j***@example.edu: enough to debug, not enough to identify (SPEC I4 masked logs)."""
    name, _, domain = address.partition("@")
    return f"{name[:1]}***@{domain}"


@celery_app.task(
    name="email.send",
    autoretry_for=(OSError,),  # network or SMTP errors (smtplib errors are OSErrors)
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=5,
)
def send_email(to: str, subject: str, text: str, escalation_id: str | None = None) -> None:
    # The body holds a one-time link, so it is never logged.
    sender = get_email_sender(get_settings())
    asyncio.run(sender.send(EmailMessage(to=to, subject=subject, text=text)))
    log.info("email_sent", to=mask_email(to), subject=subject)
    if escalation_id:
        # 9C TR9: "The student was emailed" only once the mail server took it.
        asyncio.run(mark_escalation_emailed(uuid.UUID(escalation_id)))


async def mark_escalation_emailed(escalation_id: uuid.UUID) -> None:
    from sqlalchemy import update

    from app.core.security import utcnow
    from app.models import Escalation
    from app.tasks.ingest import _with_session

    async def work(session):
        await session.execute(
            update(Escalation)
            .where(Escalation.id == escalation_id, Escalation.email_sent_at.is_(None))
            .values(email_sent_at=utcnow())
        )
        await session.commit()

    await _with_session(work)


@celery_app.task(name="escalations.retry_emails")
def retry_escalation_emails() -> int:
    """Hourly (9C C9): answered escalations whose email was never confirmed are queued again
    (at most 3 times each). Returns how many were queued."""
    from app.services.escalation_mail import retry_unsent
    from app.tasks.ingest import _with_session

    settings = get_settings()
    return asyncio.run(_with_session(lambda session: retry_unsent(session, settings)))
