"""Shared test setup. Tests run offline with fake LLM, embedder and email providers."""

import os

# Set before any app import so cached settings never see real providers or real secrets.
os.environ.update(
    {
        "ENV": "test",
        "LLM_PROVIDERS": "fake",
        "EMBED_PROVIDER": "fake",
        "EMAIL_PROVIDER": "fake",
        "JWT_SECRET": "test-only-jwt-secret-not-used-anywhere-real",
        "LOG_LEVEL": "INFO",
    }
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://askdesk:askdesk@localhost:5432/askdesk_test"
)

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
