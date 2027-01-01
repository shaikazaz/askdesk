"""How the API sends email, and the account email texts.

- EMAIL_PROVIDER=smtp: CeleryMailer queues the `email.send` task; the worker sends it.
- EMAIL_PROVIDER=fake (tests): the FakeEmailSender keeps messages in memory, no Celery.
Links carry the token after "#", so it is never sent to a server or written to access logs.
"""

import asyncio
import datetime as dt
from typing import Protocol
from zoneinfo import ZoneInfo

from fastapi import Request

from app.core.config import FAKE, Settings
from app.core.logging import get_logger
from app.providers.base import EmailMessage
from app.providers.fakes import FakeEmailSender

KOLKATA = ZoneInfo("Asia/Kolkata")


class Mailer(Protocol):
    async def send(self, message: EmailMessage, *, escalation_id: str | None = None) -> bool:
        """Send or queue. True = already sent (the caller records it); False = queued: the
        Celery task records escalations.email_sent_at itself once really sent (9C TR9)."""
        ...


class CeleryMailer:
    async def send(self, message: EmailMessage, *, escalation_id: str | None = None) -> bool:
        from app.tasks.email import send_email  # imported late: loads the Celery app

        # .delay() talks to Redis with a blocking client, so keep it off the event loop.
        await asyncio.to_thread(
            send_email.delay, message.to, message.subject, message.text, escalation_id
        )
        return False


class NoMailer:
    """EMAIL_PROVIDER=none: a demo-only server sends no email (guests have no address)."""

    async def send(self, message: EmailMessage, *, escalation_id: str | None = None) -> bool:
        get_logger("app.mail").warning("email_not_sent", reason="EMAIL_PROVIDER=none")
        return False


def make_mailer(settings: Settings) -> Mailer:
    if settings.EMAIL_PROVIDER == "none":
        return NoMailer()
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
    return EmailMessage(
        to=to,
        subject="A coordinator answered your question",
        text=(f"Hello,\n\nYou asked:\n{question}\n\nThe coordinator's answer:\n{answer}\n"),
    )


def _india_time(moment: dt.datetime) -> str:
    return moment.astimezone(KOLKATA).strftime("%d %B %Y, %H:%M") + " (India time)"


def new_login_message(
    settings: Settings,
    to: str,
    *,
    workspace_name: str,
    workspace_slug: str,
    when: dt.datetime,
    device: str,
    new_device: bool,
    ended: list[tuple[str, dt.datetime]],
) -> EmailMessage:
    """A sign-in from a new device, or one that logged out an older device (SPEC A11, A13).
    Browser and OS come from the User-Agent; no IP or location service is used."""
    base = settings.APP_BASE_URL.rstrip("/")
    lines = [
        "Hello,",
        "",
        f"Your {workspace_name} account on AskDesk was just used to sign in"
        + (" from a device it has not used before:" if new_device else ":"),
        "",
        f"  When:   {_india_time(when)}",
        f"  Device: {device}",
        "",
    ]
    if ended:
        lines.append(
            f"You can be signed in on at most {settings.MAX_SESSIONS_PER_USER} devices, so "
            "we logged out the oldest:"
        )
        lines += [f"  - {label}, signed in {_india_time(start)}" for label, start in ended]
        lines.append("")
    lines += [
        "If this was you, you don't need to do anything.",
        "",
        "Not you? Reset your password now (it logs you out on every device):",
        f"{base}/w/{workspace_slug}/forgot-password",
        "",
        f"You can see and log out your devices in AskDesk: {base}/account",
    ]
    subject = (
        "New sign-in to your AskDesk account"
        if new_device
        else "A device was logged out of your AskDesk account"
    )
    return EmailMessage(to=to, subject=subject, text="\n".join(lines) + "\n")


def data_deleted_message(
    settings: Settings, to: str, workspace_name: str, *, by: str
) -> EmailMessage:
    """SPEC I4: sent to the address just before it is deleted."""
    who = "you asked" if by == "self" else "an admin of your workspace asked"
    return EmailMessage(
        to=to,
        subject="Your AskDesk data was deleted",
        text=(
            f"Hello,\n\nAs {who}, your {workspace_name} account on AskDesk and its data were "
            "deleted: your questions and answers, feedback, questions to coordinators, "
            "signed-in devices and two-factor settings. You were logged out everywhere.\n\n"
            "Documents and answers you wrote as staff stay, shown as written by "
            '"Deleted user".\n\n'
            "This is the last email AskDesk sends to this address. If you didn't expect this, "
            "contact your department office.\n"
        ),
    )
