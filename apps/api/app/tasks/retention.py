"""Celery tasks for data retention (SPEC I4); scheduled by Celery Beat (app/worker.py)."""

import asyncio

from app.core.config import get_settings
from app.core.security import utcnow
from app.services import retention
from app.tasks.ingest import _with_session
from app.worker import celery_app


async def run_job(job: str) -> int:
    settings = get_settings()
    work = retention.daily if job == retention.DAILY else retention.guests
    counts = await _with_session(lambda session: work(session, settings, utcnow()))
    return sum(c.total for c in counts)


@celery_app.task(name="retention.daily")
def daily() -> int:
    """03:00 Asia/Kolkata: old questions, answers, feedback, escalations, sessions, tokens
    and audit rows. Returns how many rows were deleted."""
    return asyncio.run(run_job(retention.DAILY))


@celery_app.task(name="retention.guests")
def guests() -> int:
    """Hourly: demo guests whose session ended more than 24 hours ago."""
    return asyncio.run(run_job(retention.GUESTS))
