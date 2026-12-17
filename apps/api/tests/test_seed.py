"""Seed command: creates the pilot workspace, its admin and the demo workspace."""

import pytest
from sqlalchemy import func, select

from app.core.security import verify_password
from app.models import User, Workspace
from app.seed import SeedError, SeedInput, ask_password, check_input, parse_args, run_seed

GOOD = SeedInput(
    slug="cse-pilot",
    name="CSE Department",
    domain="College.EDU",
    admin_email="Head@College.edu",
    demo_slug="demo-test",
)
SECRET = "a-strong-admin-password"


async def _get_ws(session, slug):
    return (await session.execute(select(Workspace).where(Workspace.slug == slug))).scalar_one()


async def test_seed_creates_pilot_admin_and_demo(db_session):
    report = await run_seed(db_session, GOOD, lambda: SECRET)

    pilot = await _get_ws(db_session, "cse-pilot")
    assert pilot.email_domain == "college.edu" and not pilot.is_demo
    demo = await _get_ws(db_session, "demo-test")
    assert demo.is_demo and demo.email_domain is None

    admin = (
        await db_session.execute(select(User).where(User.workspace_id == pilot.id))
    ).scalar_one()
    assert admin.email == "head@college.edu"
    assert admin.role == "admin" and admin.is_active and admin.email_verified_at
    assert verify_password(admin.password_hash, SECRET)
    assert len(report) == 3
    assert not any(SECRET in line for line in report)  # the password is never printed


async def test_seed_twice_changes_nothing(db_session):
    await run_seed(db_session, GOOD, lambda: SECRET)

    def must_not_ask() -> str:
        raise AssertionError("the password must not be asked for an existing admin")

    report = await run_seed(db_session, GOOD, must_not_ask)
    assert all("already exists" in line for line in report)
    count = await db_session.scalar(select(func.count()).select_from(User))
    assert count == 1


async def test_seed_refuses_existing_slug_with_another_domain(db_session):
    await run_seed(db_session, GOOD, lambda: SECRET)
    other = SeedInput(**{**GOOD.__dict__, "domain": "other.edu", "admin_email": "a@other.edu"})
    with pytest.raises(SeedError, match="different settings"):
        await run_seed(db_session, other, lambda: SECRET)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"slug": "Bad Slug"}, "Bad slug"),
        ({"demo_slug": "cse-pilot"}, "must be different"),
        ({"admin_email": "not-an-email"}, "admin email"),
        ({"domain": "not a domain"}, "Bad email domain"),
        ({"name": "  "}, "name is empty"),
    ],
)
def test_seed_input_is_checked(change, message):
    with pytest.raises(SeedError, match=message):
        check_input(SeedInput(**{**GOOD.__dict__, **change}))


def test_password_is_asked_twice_and_must_match(capsys):
    answers = iter(["short", "a-good-password!", "typo-password!!", SECRET, SECRET])
    assert ask_password(lambda _prompt: next(answers)) == SECRET
    out = capsys.readouterr().out
    assert "at least 10" in out and "do not match" in out
    assert SECRET not in out


def test_password_gives_up_after_three_tries():
    with pytest.raises(SeedError):
        ask_password(lambda _prompt: "short")


def test_cli_arguments(monkeypatch):
    data = parse_args(
        ["--slug", "cse", "--name", "CSE", "--domain", "c.edu", "--admin-email", "a@c.edu"]
    )
    assert data.demo_slug == "demo"  # from settings
    with pytest.raises(SystemExit):
        parse_args(["--slug", "cse"])  # missing required values


async def test_seeded_admin_may_use_an_outside_address(db_session):
    outside = SeedInput(**{**GOOD.__dict__, "admin_email": "Owner@Gmail.com"})
    report = await run_seed(db_session, outside, lambda: SECRET)
    pilot = await _get_ws(db_session, "cse-pilot")
    assert pilot.email_domain == "college.edu"  # sign-ups still need @college.edu
    admin = (
        await db_session.execute(select(User).where(User.workspace_id == pilot.id))
    ).scalar_one()
    assert admin.email == "owner@gmail.com" and admin.role == "admin"
    assert any("not @college.edu" in line for line in report)


async def test_outside_admin_can_log_in_but_outsiders_cannot_sign_up(db_client, db_session, outbox):
    outside = SeedInput(**{**GOOD.__dict__, "admin_email": "owner@gmail.com"})
    await run_seed(db_session, outside, lambda: SECRET)
    login = await db_client.post(
        "/w/cse-pilot/auth/login", json={"email": "owner@gmail.com", "password": SECRET}
    )
    assert login.status_code == 200 and login.json()["role"] == "admin"
    signup = await db_client.post(
        "/w/cse-pilot/auth/signup", json={"email": "friend@gmail.com", "password": SECRET}
    )
    assert signup.status_code == 422
    # Only the new-login email of the admin's first sign-in (SPEC A11); nothing for the
    # refused sign-up.
    assert [(m.to, m.subject) for m in outbox] == [
        ("owner@gmail.com", "New sign-in to your AskDesk account")
    ]
