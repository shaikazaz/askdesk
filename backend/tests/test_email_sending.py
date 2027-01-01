"""Emails go through a Celery task (SPEC A2); the SMTP sender works with Mailpit and Gmail."""

import json

import pytest
import structlog.testing

from app.core.config import Settings
from app.providers.base import EmailMessage
from app.providers.factory import get_email_sender
from app.providers.fakes import FakeEmailSender
from app.providers.smtp import SmtpEmailSender
from app.services import mail
from app.tasks import email as email_task
from app.worker import celery_app

MSG = EmailMessage(to="ravi@college.edu", subject="Hi", text="secret link #token=abc123")


def smtp_settings(**kw) -> Settings:
    base = {
        "DATABASE_URL": "postgresql+asyncpg://u:p@db/x",
        "REDIS_URL": "redis://r:6379/0",
        "JWT_SECRET": "s" * 40,
        "SMTP_HOST": "mail.test",
        "SMTP_PORT": 2525,
        "EMAIL_PROVIDER": "smtp",
    }
    return Settings(_env_file=None, **{**base, **kw})  # type: ignore[arg-type]


class RecordingSMTP:
    instances: list["RecordingSMTP"] = []

    def __init__(self, host, port, timeout):
        self.host, self.port, self.calls, self.sent = host, port, [], []
        RecordingSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, mime):
        self.sent.append(mime)


@pytest.fixture
def fake_smtp(monkeypatch):
    RecordingSMTP.instances = []
    monkeypatch.setattr("app.providers.smtp.smtplib.SMTP", RecordingSMTP)
    return RecordingSMTP


def test_email_task_is_registered():
    assert "email.send" in celery_app.tasks


def test_task_sends_through_the_configured_sender_and_masks_the_log(monkeypatch):
    sender = FakeEmailSender()
    monkeypatch.setattr(email_task, "get_email_sender", lambda _s: sender)
    # a logger keeps the settings of its first use, so after other tests it is not captured
    monkeypatch.setattr(email_task, "log", structlog.get_logger("app.tasks.email"))
    with structlog.testing.capture_logs() as logs:
        email_task.send_email.apply(args=(MSG.to, MSG.subject, MSG.text)).get()
    assert sender.outbox == [MSG]

    sent = [x for x in logs if x.get("event") == "email_sent"]
    assert sent and sent[0]["to"] == "r***@college.edu"
    assert "abc123" not in json.dumps(logs, default=str)  # the one-time link is never logged


async def test_celery_mailer_queues_the_task(monkeypatch):
    queued = []
    monkeypatch.setattr(email_task.send_email, "delay", lambda *args: queued.append(args))
    assert await mail.CeleryMailer().send(MSG) is False  # queued, not sent yet
    assert queued == [(MSG.to, MSG.subject, MSG.text, None)]
    await mail.CeleryMailer().send(MSG, escalation_id="e1")  # 9C TR9: the task records it
    assert queued[-1] == (MSG.to, MSG.subject, MSG.text, "e1")


def test_mailer_choice_follows_the_email_provider(settings):
    assert isinstance(mail.make_mailer(settings), FakeEmailSender)  # tests: no Celery
    assert isinstance(mail.make_mailer(smtp_settings()), mail.CeleryMailer)


def test_smtp_provider_is_registered():
    assert isinstance(get_email_sender(smtp_settings()), SmtpEmailSender)


async def test_smtp_for_mailpit_sends_without_tls_or_password(fake_smtp):
    settings = smtp_settings(SMTP_USER="me@x.com", SMTP_PASSWORD="placeholder-pass")
    await SmtpEmailSender(settings).send(MSG)
    [conn] = fake_smtp.instances
    assert (conn.host, conn.port) == ("mail.test", 2525)
    assert conn.calls == []  # no password over a plain connection
    [mime] = conn.sent
    assert mime["To"] == MSG.to and mime["Subject"] == "Hi"
    assert mime["From"] == settings.EMAIL_FROM


async def test_smtp_for_gmail_uses_starttls_before_login(fake_smtp):
    settings = smtp_settings(SMTP_STARTTLS=True, SMTP_USER="me@gmail.com", SMTP_PASSWORD="app-pw")
    await SmtpEmailSender(settings).send(MSG)
    [conn] = fake_smtp.instances
    assert conn.calls == ["starttls", ("login", "me@gmail.com", "app-pw")]


def test_email_links_put_the_token_after_hash(settings):
    message = mail.verify_email_message(settings, "a@b.edu", "CSE", "tok123")
    assert f"{settings.APP_BASE_URL}/verify-email#token=tok123" in message.text
    reset = mail.reset_password_message(settings, "a@b.edu", "tok456")
    assert f"{settings.APP_BASE_URL}/reset-password#token=tok456" in reset.text
    assert "30 minutes" in reset.text
