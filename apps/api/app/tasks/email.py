"""Celery task that sends one email (SPEC A2, A5). The API only queues it, so a slow
mail server never slows down a request."""

import asyncio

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
def send_email(to: str, subject: str, text: str) -> None:
    # The body holds a one-time link, so it is never logged.
    sender = get_email_sender(get_settings())
    asyncio.run(sender.send(EmailMessage(to=to, subject=subject, text=text)))
    log.info("email_sent", to=mask_email(to), subject=subject)
