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
        ({"admin_email": "head@gmail.com"}, "admin email"),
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
