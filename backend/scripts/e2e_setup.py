"""Fresh, seeded database for the browser (Playwright) tests. TEST USE ONLY.

Run by the `api-e2e` service of the docker compose "e2e" profile before the API starts:
1. drops and creates the e2e database (only a database whose name ends in "_e2e"),
2. runs the migrations,
3. seeds: workspace "e2e" (sign-up domain e2e.test) with staff@e2e.test and
   admin@e2e.test, the demo workspace, and the fictional demo documents in both
   (processed with the configured embedder: the fake one in the e2e profile).

The account password comes from E2E_PASSWORD (a throwaway value in docker-compose.yml).
Staff and admin accounts have 2FA on with E2E_TOTP_SECRET (also a throwaway test value;
Playwright computes the codes from it). The student has no 2FA (optional for members).
It refuses to run when ENV=production or with real AI providers.
"""

import asyncio
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.core.security import hash_password, utcnow
from app.database.session import make_engine, make_sessionmaker
from app.models import User
from app.providers.factory import get_embedder
from app.seed import SeedInput, run_seed
from app.seed_demo import run_seed_demo
from app.services.authentication import twofactor
from app.services.documents.storage import DiskStorage

E2E_SLUG = "e2e"
E2E_DOMAIN = "e2e.test"
STAFF_EMAIL = f"staff@{E2E_DOMAIN}"
ADMIN_EMAIL = f"admin@{E2E_DOMAIN}"
# SPEC F2 needs two different staff members (proposer and approver); F1 a student.
STAFF_B_EMAIL = f"staff2@{E2E_DOMAIN}"
STUDENT_EMAIL = f"student@{E2E_DOMAIN}"
ACCOUNTS = ((STAFF_EMAIL, "staff"), (STAFF_B_EMAIL, "staff"), (STUDENT_EMAIL, "member"))


class E2ESetupError(Exception):
    pass


def check_safe(settings, database: str) -> None:
    if settings.ENV == "production":
        raise E2ESetupError("refusing to run with ENV=production")
    if not database.endswith("_e2e"):
        raise E2ESetupError(f"refusing to reset a database not named *_e2e: {database!r}")
    if settings.LLM_PROVIDERS != ["fake"] or settings.EMBED_PROVIDER != "fake":
        raise E2ESetupError("the e2e profile must use LLM_PROVIDERS=fake and EMBED_PROVIDER=fake")
    if "e2e" not in Path(settings.STORAGE_DIR).name:
        raise E2ESetupError(f"STORAGE_DIR must be an e2e folder: {settings.STORAGE_DIR!r}")
    if redis_db(settings.REDIS_URL) in (0, 15):
        raise E2ESetupError("REDIS_URL must use its own database (not 0 = dev, not 15 = tests)")


def redis_db(url: str) -> int:
    path = url.rsplit("/", 1)[-1] if url.count("/") >= 3 else ""
    return int(path) if path.isdigit() else 0


async def reset_redis(url: str) -> None:
    """Rate limits and lockouts of the previous run (they live in Redis, not Postgres)."""
    redis = Redis.from_url(url)
    try:
        await redis.flushdb()
    finally:
        await redis.aclose()


def empty_folder(folder: Path) -> None:
    """Files of the previous run (their rows are gone with the old database)."""
    if folder.is_dir():
        for child in folder.iterdir():
            shutil.rmtree(child) if child.is_dir() else child.unlink()


async def reset_database(url: str) -> None:
    parsed = make_url(url)
    admin = create_async_engine(
        parsed.set(database="postgres"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    name = parsed.database or ""
    # A database name can't be a bound parameter; only a plain *_e2e name is ever formatted
    # into the statement (accepted Semgrep finding, docs/SECURITY.md).
    if not re.fullmatch(r"[a-z0-9_]+_e2e", name):
        raise E2ESetupError(f"refusing to reset a database not named *_e2e: {name!r}")
    async with admin.connect() as conn:
        drop = f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'
        create = f'CREATE DATABASE "{name}"'
        # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        await conn.execute(text(drop))
        # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
        await conn.execute(text(create))
    await admin.dispose()


def check_totp_secret(secret: str) -> None:
    if not re.fullmatch(r"[A-Z2-7]{16,64}", secret):
        raise E2ESetupError("set E2E_TOTP_SECRET (base32, 16-64 characters: A-Z and 2-7)")


async def seed(settings, password: str, totp_secret: str) -> list[str]:
    engine = make_engine(settings.DATABASE_URL)
    storage = DiskStorage(settings.STORAGE_DIR)
    embedder = get_embedder(settings)
    folder = Path(os.environ.get("DEMO_DOCS_DIR", "/demo_docs"))
    try:
        async with make_sessionmaker(engine)() as session:
            report = await run_seed(
                session,
                SeedInput(
                    slug=E2E_SLUG,
                    name="E2E College",
                    domain=E2E_DOMAIN,
                    admin_email=ADMIN_EMAIL,
                    demo_slug=settings.DEMO_WORKSPACE_SLUG,
                ),
                lambda: password,
            )
            admin = (
                await session.execute(select(User).where(User.email == ADMIN_EMAIL))
            ).scalar_one()
            password_hash = hash_password(password)
            for email, role in ACCOUNTS:
                session.add(
                    User(
                        workspace_id=admin.workspace_id,
                        email=email,
                        password_hash=password_hash,
                        role=role,
                        is_active=True,
                        email_verified_at=utcnow(),
                    )
                )
                report.append(f"Created {role} {email}.")
            await session.flush()
            staff_and_admins = (
                await session.execute(
                    select(User).where(
                        User.workspace_id == admin.workspace_id,
                        User.role.in_(twofactor.REQUIRED_ROLES),
                    )
                )
            ).scalars()
            for user in staff_and_admins:  # SPEC A10: required for them
                user.totp_secret_enc = twofactor.encrypt_secret(settings, totp_secret)
                user.totp_enabled_at = utcnow()
                report.append(f"2FA on for {user.email}.")
            await session.commit()
            for slug, require_demo in ((settings.DEMO_WORKSPACE_SLUG, True), (E2E_SLUG, False)):
                report += await run_seed_demo(
                    session,
                    folder=folder,
                    workspace_slug=slug,
                    storage=storage,
                    embedder=embedder,
                    settings=settings,
                    require_demo=require_demo,
                )
    finally:
        await engine.dispose()
    return report


def main() -> int:
    settings = get_settings()
    database = make_url(settings.DATABASE_URL).database or ""
    password = os.environ.get("E2E_PASSWORD", "")
    totp_secret = os.environ.get("E2E_TOTP_SECRET", "")
    try:
        check_safe(settings, database)
        if len(password) < 10:
            raise E2ESetupError("set E2E_PASSWORD (at least 10 characters)")
        check_totp_secret(totp_secret)
    except E2ESetupError as exc:
        print(f"e2e setup stopped: {exc}", file=sys.stderr)
        return 1
    asyncio.run(reset_database(settings.DATABASE_URL))
    empty_folder(Path(settings.STORAGE_DIR))
    asyncio.run(reset_redis(settings.REDIS_URL))
    subprocess.run(["alembic", "upgrade", "head"], check=True)  # noqa: S607
    for line in asyncio.run(seed(settings, password, totp_secret)):
        print(line)
    print(f"e2e database {database} is ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
