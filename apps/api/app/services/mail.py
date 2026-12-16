"""How the API sends email, and the account email texts.

- EMAIL_PROVIDER=smtp: CeleryMailer queues the `email.send` task; the worker sends it.
- EMAIL_PROVIDER=fake (tests): the FakeEmailSender keeps messages in memory, no Celery.
Links carry the token after "#", so it is never sent to a server or written to access logs.
"""

import asyncio
from typing import Protocol

from fastapi import Request

from app.core.config import FAKE, Settings
from app.providers.base import EmailMessage
from app.providers.fakes import FakeEmailSender


class Mailer(Protocol):
    async def send(self, message: EmailMessage) -> None: ...


class CeleryMailer:
    async def send(self, message: EmailMessage) -> None:
        from app.tasks.email import send_email  # imported late: loads the Celery app

        # .delay() talks to Redis with a blocking client, so keep it off the event loop.
        await asyncio.to_thread(send_email.delay, message.to, message.subject, message.text)


def make_mailer(settings: Settings) -> Mailer:
    return FakeEmailSender() if settings.EMAIL_PROVIDER == FAKE else CeleryMailer()


def get_mailer(request: Request) -> Mailer:
    return request.app.state.mailer


def _link(settings: Settings, page: str, token: str) -> str:
    return f"{settings.APP_BASE_URL.rstrip('/')}/{page}#token={token}"


def verify_email_message(
    settings: Settings, to: str, workspace_name: str, token: str
) -> EmailMessage:
    hours = settings.VERIFY_TOKEN_HOURS
    return EmailMessage(
        to=to,
        subject="Confirm your AskDesk email",
        text=(
            f"Hello,\n\nConfirm your email to finish creating your {workspace_name} account "
            f"on AskDesk:\n\n{_link(settings, 'verify-email', token)}\n\n"
            f"This link works once and expires in {hours} hours.\n"
            "If you did not sign up, ignore this email.\n"
        ),
    )


def already_registered_message(settings: Settings, to: str, workspace_name: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject="You already have an AskDesk account",
        text=(
            f"Hello,\n\nSomeone (maybe you) tried to sign up for {workspace_name} on AskDesk "
            "with this email, but it already has an account.\n\n"
            "Log in, or use 'Forgot password' if you don't remember your password.\n"
            "If this was not you, you can ignore this email.\n"
        ),
    )


def reset_password_message(settings: Settings, to: str, token: str) -> EmailMessage:
    minutes = settings.RESET_TOKEN_MINUTES
    return EmailMessage(
        to=to,
        subject="Reset your AskDesk password",
        text=(
            "Hello,\n\nUse this link to choose a new password:\n\n"
            f"{_link(settings, 'reset-password', token)}\n\n"
            f"This link works once and expires in {minutes} minutes. "
            "Resetting your password logs you out on every device.\n"
            "If you did not ask for this, ignore this email: your password stays the same.\n"
        ),
    )


def escalation_answered_message(
    settings: Settings, to: str, question: str, answer: str
) -> EmailMessage:
    """A coordinator answered the student's question (SPEC F1)."""
    link = f"{settings.APP_BASE_URL.rstrip('/')}/my-escalations"
    return EmailMessage(
        to=to,
        subject="A coordinator answered your question",
        text=(
            f"Hello,\n\nYou asked:\n{question}\n\nThe coordinator's answer:\n{answer}\n\n"
            f"You can also read it in AskDesk: {link}\n"
        ),
    )
