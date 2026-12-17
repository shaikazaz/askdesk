"""SPEC A15: weak passwords are refused at signup, reset and change, with a clear reason.

The common list is the bundled SecLists 10k file (offline). Existing passwords keep
working: the rules run only when a password is set.
"""

import re

import pytest
from sqlalchemy import select

from app.core.security import (
    common_passwords,
    hash_password,
    password_problem,
    verify_password,
)
from app.models import EmailToken, User
from tests.auth_helpers import make_active_user
from tests.factories import make_workspace


@pytest.mark.parametrize(
    "password",
    [
        "password123",  # the owner's human check: a listed word + digits
        "1234567890",  # listed as it is
        "qwertyuiop",
        "Sunshine2025!",  # case and symbols do not help
        "!!football99",  # junk before and after
        "PASSWORD1234",
    ],
)
def test_common_passwords_are_refused(password):
    problem = password_problem(password)
    assert problem is not None and "too common" in problem


@pytest.mark.parametrize(
    "password",
    ["correct-horse-battery", "violet tram 77 ladder", "Kx9#mQ2!vLp4", "playwright-only-pass-7341"],
)
def test_good_passwords_pass(password):
    assert password_problem(password, email="ravi@college.edu", workspace_slug="cse") is None


def test_the_bundled_list_is_the_10k_list():
    words = common_passwords()
    assert 9_900 <= len(words) <= 10_001
    assert {"password", "123456", "qwerty"} <= words


@pytest.mark.parametrize(
    ("password", "reason"),
    [
        ("my-askdesk-pass-1", '"askdesk"'),
        ("MyAskDeskLogin99", '"askdesk"'),
        ("ravi.kumar-secret-9", "email name"),  # the whole email name
        ("kumar-is-my-name", "email name"),  # a 4+ letter part of it
        ("cse-dept-rocks-42", "workspace"),
        ("short", "at least 10"),
        ("x" * 129, "at most 128"),
    ],
)
def test_personal_and_length_rules_say_why(password, reason):
    problem = password_problem(password, email="ravi.kumar@college.edu", workspace_slug="cse")
    assert problem is not None and reason in problem


def test_short_email_parts_are_not_used():
    # "al" (2 letters) would refuse every password with "al" in it: ignored.
    assert password_problem("totally-fine-goal-77", email="al@college.edu") is None


# --- through the API ---------------------------------------------------------------------


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse", email_domain="college.edu")


async def _verify_token(db_client, outbox) -> str:
    await db_client.post("/w/cse/auth/signup", json={"email": "ravi@college.edu"})
    match = re.search(r"#token=([A-Za-z0-9_-]+)", outbox[-1].text)
    assert match
    return match.group(1)


async def test_the_verify_page_refuses_a_common_password(db_client, db_session, ws, outbox):
    # 9C Q6: the password is chosen on the verify page, so the rules apply there
    token = await _verify_token(db_client, outbox)
    response = await db_client.post(
        "/auth/verify-email", json={"token": token, "password": "password123"}
    )
    assert response.status_code == 422
    assert "too common" in response.json()["error"]["message"]
    user = (await db_session.execute(select(User))).scalar_one()
    assert not user.is_active and user.password_hash is None


async def test_the_verify_page_refuses_the_email_name_and_workspace(db_client, ws, outbox):
    token = await _verify_token(db_client, outbox)
    for password in ("ravi-forever-2027", "cse-student-2027x"):
        response = await db_client.post(
            "/auth/verify-email", json={"token": token, "password": password}
        )
        assert response.status_code == 422, password


async def _reset_token(db_client, outbox) -> str:
    await db_client.post("/w/cse/auth/password-reset", json={"email": "ravi@college.edu"})
    match = re.search(r"#token=([A-Za-z0-9_-]+)", outbox[-1].text)
    assert match
    return match.group(1)


async def test_reset_refuses_a_weak_password_and_the_link_still_works(
    db_client, db_session, ws, outbox
):
    user = await make_active_user(db_session, ws, email="ravi@college.edu")
    token = await _reset_token(db_client, outbox)
    for weak in ("password123", "ravi-new-password-1"):  # common list; email name
        response = await db_client.post(
            "/auth/password-reset/confirm", json={"token": token, "password": weak}
        )
        assert response.status_code == 422, weak
    row = (await db_session.execute(select(EmailToken))).scalar_one()
    assert row.used_at is None  # refused before the commit: the link is not used up
    ok = await db_client.post(
        "/auth/password-reset/confirm", json={"token": token, "password": "violet tram 77 ladder"}
    )
    assert ok.status_code == 204
    await db_session.refresh(user)
    assert verify_password(user.password_hash, "violet tram 77 ladder")


async def test_existing_weak_passwords_still_log_in(db_client, db_session, ws):
    # Users who chose a weak password before A15 are not forced to change it.
    await make_active_user(
        db_session, ws, email="old@college.edu", password_hash=hash_password("password123")
    )
    response = await db_client.post(
        "/w/cse/auth/login", json={"email": "old@college.edu", "password": "password123"}
    )
    assert response.status_code == 200


def test_the_e2e_password_passes_in_the_e2e_workspace():
    # Playwright signs up in the "e2e" workspace with this throwaway password: it must not
    # contain "e2e" (the workspace slug), or the browser tests can't create an account.
    assert password_problem("playwright-only-pass-7341", workspace_slug="e2e") is None
    assert password_problem("e2e-only-password-123", workspace_slug="e2e") is not None
