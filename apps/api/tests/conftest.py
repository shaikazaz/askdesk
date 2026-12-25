"""Shared test setup.

- Tests run offline with fake LLM, embedder and email providers.
- A separate test database (<your db>_test) is dropped, recreated and migrated once per run.
- Each DB test runs inside a transaction that is rolled back afterwards.
"""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

# Set before any app import so cached settings never see real providers or real secrets.
os.environ.update(
    {
        "ENV": "test",
        "LLM_PROVIDERS": "fake",
        "SEARCH_REWRITE_PROVIDERS": "fake",
        "EMBED_PROVIDER": "fake",
        "EMAIL_PROVIDER": "fake",
        "JWT_SECRET": "test-only-jwt-secret-not-used-anywhere-real",
        "LOG_LEVEL": "INFO",
        # 9C2 AC5 pads sign-up/reset answers to 400 ms: not in tests (one test sets it)
        "EMAIL_RESPONSE_FLOOR_MS": "0",
        # 9C2 SE4: a full test run leaves tens of thousands of rolled-back chunks in the HNSW
        # index (VACUUM never runs mid-run); production keeps the default bound
        "HNSW_MAX_SCAN_TUPLES": "2000000",
    }
)
# Docker passes the real .env to the container (and Settings reads the repo .env on a host):
# blank real third-party secrets, so a test can never call Groq, Gemini, Gmail, Brevo or Sentry and
# "no key" tests stay true (found when the owner added a real GROQ_API_KEY, 2026-12-16).
# An empty environment variable wins over the .env file.
os.environ.update(
    dict.fromkeys(
        ("GROQ_API_KEY", "GEMINI_API_KEY", "SMTP_PASSWORD", "BREVO_API_KEY", "SENTRY_DSN"), ""
    )
)
# The owner's real 2FA encryption key (.env) must never be used by tests: they use the
# fixed dev key (found 2026-12-17: with the real key in .env, the "production refuses the dev
# key" test saw the real key instead of the default).
os.environ.pop("TOTP_ENCRYPTION_KEY", None)
# Tests always use Redis database 15 and empty it before each test, so they can never
# touch the dev database 0 (the Celery queue and real rate-limit counters live there).
# TEST_REDIS_DB (never 0) with TEST_DATABASE_URL lets two halves of the suite run side by side.
os.environ["REDIS_URL"] = urlunsplit(
    urlsplit(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))._replace(
        path=f"/{max(1, int(os.environ.get('TEST_REDIS_DB', '15')))}"
    )
)
# The test client calls the API without the "/api" prefix that Vite and Caddy strip.
os.environ["API_PATH_PREFIX"] = ""
# D91: one more AI call for some questions; the scripted replies of older tests do not expect it.
# tests/test_meaning.py turns it on.
os.environ["UNDERSTAND_BY_AI"] = "false"
os.environ["SHORT_ANSWER_FIRST"] = "false"  # D93, the same; tests/test_short_answer.py turns it on

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.db.session import get_session
from app.main import create_app
from app.services.ingest_queue import RecordingIngestQueue
from app.services.storage import DiskStorage

pytest_plugins = ["pytester"]  # 9C2 QA4 tests the CI-only skip rule

API_DIR = Path(__file__).resolve().parents[1]
_FALLBACK_URL = "postgresql+asyncpg://askdesk:askdesk@localhost:5432/askdesk"


def _test_database_url() -> str:
    """TEST_DATABASE_URL if set, else DATABASE_URL (env or .env) with "_test" on the db name."""
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    try:
        base = Settings().DATABASE_URL  # type: ignore[call-arg]
    except ValidationError:
        base = _FALLBACK_URL
    url = make_url(base)
    name = url.database or "askdesk"
    if not name.endswith("_test"):
        url = url.set(database=f"{name}_test")
    return url.render_as_string(hide_password=False)


TEST_DATABASE_URL = _test_database_url()
os.environ["DATABASE_URL"] = TEST_DATABASE_URL  # the app under test only ever sees the test DB


async def recreate_database(url: str) -> None:
    """Drop and create an empty database (used for the test DB and the migration test DB)."""
    parsed = make_url(url)
    name = parsed.database or ""
    if not re.fullmatch(r"[a-z0-9_]+_test(_[a-z0-9_]+)?", name):
        raise RuntimeError(f"refusing to recreate a database not named like a test DB: {name!r}")
    admin = create_async_engine(
        parsed.set(database="postgres"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        await conn.execute(text(f'CREATE DATABASE "{name}"'))
    await admin.dispose()


async def drop_database(url: str) -> None:
    parsed = make_url(url)
    admin = create_async_engine(
        parsed.set(database="postgres"), isolation_level="AUTOCOMMIT", poolclass=NullPool
    )
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{parsed.database}" WITH (FORCE)'))
    await admin.dispose()


def alembic_config(connection: Connection) -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.attributes["connection"] = connection
    return cfg


def run_upgrade(connection: Connection, target: str = "head") -> None:
    command.upgrade(alembic_config(connection), target)


def run_downgrade(connection: Connection, target: str = "base") -> None:
    command.downgrade(alembic_config(connection), target)


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture
async def app(settings: Settings, tmp_path):
    app = create_app(settings)
    # Uploads go to a temp folder; ingestion jobs are recorded instead of sent to Celery.
    app.state.storage = DiskStorage(tmp_path / "uploads")
    app.state.ingest_queue = RecordingIngestQueue()
    yield app
    await app.state.redis.aclose()


@pytest.fixture
def storage(app) -> DiskStorage:
    return app.state.storage


@pytest.fixture
def ingest_queue(app) -> RecordingIngestQueue:
    return app.state.ingest_queue


@pytest.fixture
async def redis(app):
    """The app's Redis (test database 15), emptied before the test."""
    await app.state.redis.flushdb()
    return app.state.redis


@pytest.fixture
def outbox(app):
    """Emails the app sent during the test (FakeEmailSender)."""
    return app.state.mailer.outbox


@pytest.fixture
async def client(app):
    """HTTP client for tests that don't touch the database."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture(scope="session")
async def db_engine():
    await recreate_database(TEST_DATABASE_URL)
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(run_upgrade)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session(db_engine):
    """A session inside a transaction that is always rolled back after the test.

    Code under test may call commit(): with create_savepoint it only releases a savepoint,
    so nothing reaches the database for real.
    """
    async with db_engine.connect() as conn:
        outer = await conn.begin()
        session = AsyncSession(
            bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
        try:
            yield session
        finally:
            await session.close()
            await outer.rollback()


def _https_client(app) -> AsyncClient:
    # https, so the client sends back the Secure cookies the API sets (like a browser).
    return AsyncClient(transport=ASGITransport(app=app), base_url="https://test")


@pytest.fixture
async def db_client(app, db_session, redis):
    """HTTP client whose requests use the rolled-back test session and a clean Redis."""

    async def _session_override():
        yield db_session

    app.dependency_overrides[get_session] = _session_override
    async with _https_client(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
async def make_client(app, db_client):
    """Extra clients (other browsers) that share the same app and test session."""
    clients: list[AsyncClient] = []

    def _make() -> AsyncClient:
        c = _https_client(app)
        clients.append(c)
        return c

    yield _make
    for c in clients:
        await c.aclose()


@pytest.fixture(autouse=True)
def fixed_rate_limit_clock(monkeypatch):
    """Rate limits use fixed one-minute windows. With the real clock, a test that makes 11
    requests can cross a minute boundary, the counter starts again and the expected 429
    never comes (a flaky failure). Every test sees the same moment: 30 s into a minute."""
    from app.core import ratelimit

    monkeypatch.setattr(ratelimit, "_clock", lambda: 1_800_000_030.0)


# 9C2 QA4: some tests skip on the laptop because a path is not mounted in the api container
# (.github, docker-compose.yml, evals/, the repo root). In CI (GitHub sets CI=true) those
# paths exist, so such a skip means a path moved and the test silently stopped running:
# it fails instead. Skips for things CI never has (the private pilot set) stay skips.
CI_ONLY_SKIP_WORDS = ("runs in CI", "not mounted", "repo root not available")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if not (report.skipped and os.environ.get("CI") == "true"):
        return
    reason = report.longrepr[-1] if isinstance(report.longrepr, tuple) else str(report.longrepr)
    if any(word in str(reason) for word in CI_ONLY_SKIP_WORDS):
        report.outcome = "failed"
        report.longrepr = f"skipped in CI, but this test must run there: {reason}"
