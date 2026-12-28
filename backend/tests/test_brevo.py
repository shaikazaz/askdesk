"""Real emails through Brevo's HTTPS API (DECISIONS D79). Offline: a mock transport."""

import json

import httpx
import pytest
import structlog.testing
from pydantic import SecretStr

from app.providers.base import EmailMessage
from app.providers.brevo import (
    BrevoEmailSender,
    EmailNotSentError,
    EmailRefusedError,
    is_test_address,
)
from app.providers.factory import get_email_sender
from app.services import mail
from app.tasks import email as email_task

MSG = EmailMessage(to="ravi@college.edu", subject="Hi", text="secret link #token=abc123")
KEY = "test-only-brevo-key-not-real"


@pytest.fixture
def brevo_settings(settings):
    return settings.model_copy(
        update={
            "EMAIL_PROVIDER": "brevo",
            "BREVO_API_KEY": SecretStr(KEY),
            "EMAIL_FROM": "AskDesk <owner@gmail.com>",
        }
    )


def sender(settings, answer, seen=None):
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer, json={"message": "about ravi@college.edu"})

    return BrevoEmailSender(settings, transport=httpx.MockTransport(handle))


async def test_sends_one_text_email_from_the_verified_sender(brevo_settings):
    seen: list[httpx.Request] = []
    await sender(brevo_settings, 201, seen).send(MSG)
    [request] = seen
    assert str(request.url) == "https://api.brevo.com/v3/smtp/email"
    assert request.headers["api-key"] == KEY
    assert json.loads(request.content) == {
        "sender": {"email": "owner@gmail.com", "name": "AskDesk"},
        "to": [{"email": MSG.to}],
        "subject": MSG.subject,
        "textContent": MSG.text,
    }


@pytest.mark.parametrize("answer", [429, 500, 503, httpx.ConnectError("no route")])
async def test_a_passing_problem_is_tried_again(brevo_settings, answer):
    with pytest.raises(EmailNotSentError) as error:
        await sender(brevo_settings, answer).send(MSG)
    assert isinstance(error.value, email_task.send_email.autoretry_for)


@pytest.mark.parametrize("answer", [400, 401, 403])
async def test_a_refusal_is_not_tried_again_and_shows_no_address_or_key(brevo_settings, answer):
    with pytest.raises(EmailRefusedError, match=str(answer)) as error:
        await sender(brevo_settings, answer).send(MSG)
    assert not isinstance(error.value, email_task.send_email.autoretry_for)
    assert "ravi" not in str(error.value) and KEY not in str(error.value)


async def test_test_addresses_and_an_empty_key_never_reach_brevo(brevo_settings):
    seen: list[httpx.Request] = []
    with pytest.raises(EmailRefusedError, match="test address"):
        to_test = EmailMessage(to="staff@askdesk.local", subject="Hi", text="x")
        await sender(brevo_settings, 201, seen).send(to_test)
    no_key = brevo_settings.model_copy(update={"BREVO_API_KEY": None})
    with pytest.raises(EmailRefusedError, match="BREVO_API_KEY"):
        await sender(no_key, 201, seen).send(MSG)
    assert seen == []


def test_which_addresses_count_as_test_addresses():
    for address in ("a@example.com", "a@x.example.edu", "a@b.test", "a@LOCALHOST", "a@b.invalid."):
        assert is_test_address(address), address
    for address in ("a@gmail.com", "a@college.edu", "a@myexample.com", "a@test.ac.in"):
        assert not is_test_address(address), address


def test_a_refused_email_is_never_logged_as_sent(brevo_settings, monkeypatch):
    monkeypatch.setattr(email_task, "get_email_sender", lambda _s: sender(brevo_settings, 401))
    with structlog.testing.capture_logs() as logs:
        result = email_task.send_email.apply(args=(MSG.to, MSG.subject, MSG.text))
    assert isinstance(result.result, EmailRefusedError)
    assert not [x for x in logs if x.get("event") == "email_sent"]
    assert "abc123" not in json.dumps(logs, default=str)


def test_brevo_is_registered_and_goes_through_the_worker(brevo_settings):
    assert isinstance(get_email_sender(brevo_settings), BrevoEmailSender)
    assert isinstance(mail.make_mailer(brevo_settings), mail.CeleryMailer)
