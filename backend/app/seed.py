"""Create the pilot workspace with its first admin, and the public demo workspace.

Run it yourself in a terminal (it asks for the admin password; nothing is printed):

    docker compose run --rm api python -m app.seed --slug <slug> --name "<name>" \\
        --domain <college.edu> --admin-email <you@college.edu>

Safe to run again: existing workspaces and accounts are kept as they are.
"""

import argparse
import asyncio
import getpass
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import (
    email_domain,
    hash_password,
    is_valid_email,
    normalize_email,
    password_problem,
    utcnow,
)
from app.database.session import make_engine, make_sessionmaker
from app.models import User, Workspace

SLUG_RE = r"^[a-z0-9][a-z0-9-]{1,39}$"
DEMO_NAME = "AskDesk Demo"


class SeedError(Exception):
    """A problem the person running the command must fix (shown without a stack trace)."""


@dataclass(frozen=True)
class SeedInput:
    slug: str
    name: str
    domain: str
    admin_email: str
    demo_slug: str
    demo_name: str = DEMO_NAME
    demo_only: bool = False  # 9E E5: only the public demo workspace (no pilot, no admin)


def check_input(data: SeedInput) -> SeedInput:
    if data.demo_only:
        if not re.fullmatch(SLUG_RE, data.demo_slug):
            raise SeedError(
                f"Bad slug {data.demo_slug!r}: use 2-40 lowercase letters, digits or '-'."
            )
        return data
    domain = data.domain.strip().lower().lstrip("@")
    email = normalize_email(data.admin_email)
    for slug in (data.slug, data.demo_slug):
        if not re.fullmatch(SLUG_RE, slug):
            raise SeedError(f"Bad slug {slug!r}: use 2-40 lowercase letters, digits or '-'.")
    if data.slug == data.demo_slug:
        raise SeedError("The pilot slug and the demo slug must be different.")
    if not is_valid_email(f"x@{domain}"):
        raise SeedError(f"Bad email domain {domain!r}.")
    # The seeded admin may use any address (the person running this is trusted).
    # Sign-ups through the API must still use the workspace domain (SPEC A2).
    if not is_valid_email(email):
        raise SeedError("The admin email is not a valid email address.")
    if not data.name.strip():
        raise SeedError("The workspace name is empty.")
    return SeedInput(data.slug, data.name.strip(), domain, email, data.demo_slug, data.demo_name)


def ask_password(prompt: Callable[[str], str] = getpass.getpass, attempts: int = 3) -> str:
    """Ask twice (hidden typing) until both match and the password is allowed."""
    for _ in range(attempts):
        first = prompt("Admin password (hidden): ")
        problem = password_problem(first)
        if problem:
            print(problem)
            continue
        if prompt("Type it again: ") != first:
            print("The two passwords do not match.")
            continue
        return first
    raise SeedError("No valid password given.")


async def _workspace(session: AsyncSession, slug: str) -> Workspace | None:
    return (
        await session.execute(select(Workspace).where(Workspace.slug == slug))
    ).scalar_one_or_none()


async def run_seed(
    session: AsyncSession,
    data: SeedInput,
    get_password: Callable[[], str],
    *,
    demo_only: bool = False,
) -> list[str]:
    """Create what is missing; never change what exists. Returns what happened.
    demo_only (production without ALLOW_PRIVATE_WORKSPACES, 9E E5): only the demo workspace."""
    data = check_input(data)
    report: list[str] = []
    if demo_only:
        report.append(
            "Production: only the demo workspace is created (ALLOW_PRIVATE_WORKSPACES is off)."
        )
        await _seed_demo(session, data, report)
        await session.commit()
        return report

    pilot = await _workspace(session, data.slug)
    if pilot is None:
        pilot = Workspace(slug=data.slug, name=data.name, email_domain=data.domain)
        session.add(pilot)
        await session.flush()
        report.append(f"Created workspace '{data.slug}' (sign-up domain @{data.domain}).")
    elif pilot.is_demo or (pilot.email_domain or "").lower() != data.domain:
        raise SeedError(f"Workspace '{data.slug}' already exists with different settings.")
    else:
        report.append(f"Workspace '{data.slug}' already exists: kept as it is.")

    admin = (
        await session.execute(
            select(User).where(User.workspace_id == pilot.id, User.email == data.admin_email)
        )
    ).scalar_one_or_none()
    if admin is None:
        session.add(
            User(
                workspace_id=pilot.id,
                email=data.admin_email,
                password_hash=hash_password(get_password()),
                role="admin",
                is_active=True,
                email_verified_at=utcnow(),
            )
        )
        report.append(f"Created admin {data.admin_email}.")
        if email_domain(data.admin_email) != data.domain:
            report.append(
                f"Note: the admin email is not @{data.domain}. That is allowed for this admin; "
                "everyone else must sign up with an @" + data.domain + " address."
            )
    else:
        report.append(f"{data.admin_email} already exists: password and role not changed.")

    await _seed_demo(session, data, report)
    await session.commit()
    return report


async def _seed_demo(session: AsyncSession, data: SeedInput, report: list[str]) -> None:
    demo = await _workspace(session, data.demo_slug)
    if demo is None:
        session.add(Workspace(slug=data.demo_slug, name=data.demo_name, is_demo=True))
        report.append(f"Created public demo workspace '{data.demo_slug}'.")
    elif not demo.is_demo:
        raise SeedError(f"Workspace '{data.demo_slug}' exists but is not a demo workspace.")
    else:
        report.append(f"Demo workspace '{data.demo_slug}' already exists: kept as it is.")


def parse_args(argv: list[str] | None = None) -> SeedInput:
    parser = argparse.ArgumentParser(description="Create the pilot and demo workspaces.")
    parser.add_argument("--slug", help="pilot workspace slug, e.g. cse")
    parser.add_argument("--name", help='pilot workspace name, e.g. "CSE Dept"')
    parser.add_argument("--domain", help="sign-up email domain, e.g. college.edu")
    parser.add_argument("--admin-email", help="the first admin's email")
    parser.add_argument("--demo-slug", default=None, help="demo slug (default: from settings)")
    parser.add_argument(
        "--demo-only", action="store_true", help="create only the public demo workspace"
    )
    args = parser.parse_args(argv)
    demo_slug = args.demo_slug or get_settings().DEMO_WORKSPACE_SLUG
    if args.demo_only:
        return SeedInput("", "", "", "", demo_slug, demo_only=True)
    missing = [
        f"--{k.replace('_', '-')}"
        for k in ("slug", "name", "domain", "admin_email")
        if not getattr(args, k)
    ]
    if missing:
        parser.error(f"{', '.join(missing)} needed (or --demo-only for the demo workspace alone)")
    return SeedInput(
        slug=args.slug,
        name=args.name,
        domain=args.domain,
        admin_email=args.admin_email,
        demo_slug=demo_slug,
    )


async def _main(data: SeedInput) -> list[str]:
    engine = make_engine(get_settings().DATABASE_URL)
    try:
        async with make_sessionmaker(engine)() as session:
            settings = get_settings()
            demo_only = data.demo_only or (
                settings.ENV == "production" and not settings.ALLOW_PRIVATE_WORKSPACES
            )
            return await run_seed(session, data, ask_password, demo_only=demo_only)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    try:
        data = check_input(parse_args(argv))
        for line in asyncio.run(_main(data)):
            print(line)
    except SeedError as exc:
        print(f"Seed stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
