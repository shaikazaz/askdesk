"""The retention jobs inside the API, for a server without a Celery worker (RETENTION_IN_API).

Runs once at startup and then every hour. Both jobs are idempotent (services/retention.py), so
running the daily one every hour only finds nothing to do; a server that sleeps and wakes
catches up at once.
"""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.logging import get_logger
from app.core.security import utcnow
from app.services import retention

log = get_logger("app.retention")
EVERY_SECONDS = 3600


async def run_once(sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    for job in (retention.guests, retention.daily):
        try:
            async with sessionmaker() as session:
                await job(session, settings, utcnow())
        except Exception as exc:  # a failed cleanup must never stop the API; it runs again
            log.error("retention_failed", job=job.__name__, error=type(exc).__name__)


async def retention_loop(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    every_seconds: float = EVERY_SECONDS,
) -> None:
    while True:
        await run_once(sessionmaker, settings)
        await asyncio.sleep(every_seconds)
