"""Async engine and session factory. One engine per app, created in create_app()."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def make_engine(url: str) -> AsyncEngine:
    # Small pool: the laptop has 8 GB RAM and the VM is small.
    # hide_parameters (SPEC I4, 9C P5): a failing statement's values (a question, an email)
    # are never copied into the exception text that ends up in the logs.
    return create_async_engine(
        url, pool_pre_ping=True, pool_size=5, max_overflow=5, hide_parameters=True
    )


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request. Tests override it."""
    async with request.app.state.sessionmaker() as session:
        yield session
