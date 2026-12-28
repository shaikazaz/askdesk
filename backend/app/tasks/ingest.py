"""Celery task that ingests one document (SPEC C1).

- Retries with exponential backoff when Ollama can't be reached; after the last try the
  document is marked failed with a reason.
- A 5-minute soft time limit: the document becomes failed ("took longer than 5 minutes").
  The hard limit (30 s later) kills the worker process if even that gets stuck.
- Any other error: failed with a general reason; the stack trace goes to the log.
"""

import asyncio
import random
import uuid

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.logging import get_logger
from app.providers.factory import get_embedder
from app.services.documents.storage import DiskStorage
from app.services.rag.ingestion import ingest
from app.worker import celery_app

log = get_logger("app.tasks.ingest")
_settings = get_settings()
SOFT_TIME_LIMIT = _settings.INGEST_SOFT_TIME_LIMIT_SECONDS


def backoff_seconds(retries: int) -> float:
    """10 s, 20 s, 40 s, ... (at most 5 minutes), plus up to 5 s of jitter."""
    return min(10 * 2**retries, 300) + random.uniform(0, 5)  # noqa: S311  # not for security


async def _with_session(work):
    settings = get_settings()
    # NullPool: each task opens its own connection and closes it at the end.
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool, hide_parameters=True)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            return await work(session)
    finally:
        await engine.dispose()


async def run_read_token(document_id: uuid.UUID) -> uuid.UUID | None:
    return await _with_session(lambda session: ingest.read_job_token(session, document_id))


async def run_ingest(document_id: uuid.UUID, job_token: uuid.UUID | None) -> str:
    settings = get_settings()
    return await _with_session(
        lambda session: ingest.ingest_document(
            session,
            document_id=document_id,
            storage=DiskStorage(settings.STORAGE_DIR),
            embedder=get_embedder(settings),
            settings=settings,
            token=job_token,
        )
    )


async def run_mark_failed(
    document_id: uuid.UUID, reason: str, job_token: uuid.UUID | None = None
) -> bool:
    return await _with_session(
        lambda session: ingest.mark_failed(session, document_id, reason, token=job_token)
    )


MAX_DELIVERIES = 2  # starts of the same attempt (the first + one re-queue after a crash)


def too_many_deliveries(task_id: str, attempt: int) -> bool:
    """Count this start of the job in Redis (kept a day); True past MAX_DELIVERIES. Keyed by
    the Celery task id (the same for a re-queued message; a new Reprocess is a new task)."""
    import redis

    client = redis.Redis.from_url(get_settings().REDIS_URL)
    try:
        key = f"ingest:deliveries:{task_id}:{attempt}"
        with client.pipeline() as pipe:
            pipe.incr(key)
            pipe.expire(key, 86400)
            count, _ = pipe.execute()
        return int(count) > MAX_DELIVERIES
    except redis.RedisError:
        return False  # never block ingestion because the counter is down
    finally:
        client.close()


@celery_app.task(
    bind=True,
    name="documents.ingest",
    soft_time_limit=SOFT_TIME_LIMIT,
    time_limit=SOFT_TIME_LIMIT + 30,
    max_retries=_settings.INGEST_MAX_RETRIES,
)
def ingest_document_task(self, document_id: str) -> str:
    doc_id = uuid.UUID(document_id)
    # 9C2 DO9: this job's token; every failure below fails the document only if no newer
    # (re)process has taken it over meanwhile.
    token = asyncio.run(run_read_token(doc_id))
    if too_many_deliveries(self.request.id or document_id, self.request.retries):
        # 9C Q7: acks_late re-queues a job whose worker died; a file that kills the worker
        # (out of memory) would loop forever. The third start of the same attempt gives up.
        log.error("ingest_crashed_the_worker_twice", document_id=document_id)
        asyncio.run(run_mark_failed(doc_id, ingest.CRASHED_REASON, token))
        return "failed"
    try:
        return asyncio.run(run_ingest(doc_id, token))
    except SoftTimeLimitExceeded:
        asyncio.run(run_mark_failed(doc_id, ingest.TIMEOUT_REASON, token))
        return "failed"
    except ingest.TransientIngestError as exc:
        if self.request.retries >= self.max_retries:
            asyncio.run(
                run_mark_failed(doc_id, ingest.unavailable_reason(self.max_retries + 1), token)
            )
            return "failed"
        log.warning("ingest_retry", document_id=document_id, attempt=self.request.retries + 1)
        raise self.retry(exc=exc, countdown=backoff_seconds(self.request.retries)) from exc
    except Exception:
        log.exception("ingest_crashed", document_id=document_id)
        asyncio.run(run_mark_failed(doc_id, ingest.INTERNAL_REASON, token))
        return "failed"


async def run_reingest_published(document_id: uuid.UUID) -> str:
    settings = get_settings()
    return await _with_session(
        lambda session: ingest.reingest_published(
            session,
            document_id=document_id,
            storage=DiskStorage(settings.STORAGE_DIR),
            embedder=get_embedder(settings),
            settings=settings,
        )
    )


@celery_app.task(
    bind=True,
    name="documents.reprocess_published",
    soft_time_limit=SOFT_TIME_LIMIT,
    time_limit=SOFT_TIME_LIMIT + 30,
    max_retries=_settings.INGEST_MAX_RETRIES,
)
def reprocess_published_task(self, document_id: str) -> str:
    """SPEC D9: new chunks for a published document; it stays published throughout, and on
    any failure it keeps its old chunks (nothing to mark failed)."""
    try:
        return asyncio.run(run_reingest_published(uuid.UUID(document_id)))
    except SoftTimeLimitExceeded:
        log.warning("reprocess_published_timeout", document_id=document_id)
        return "failed"
    except ingest.TransientIngestError as exc:
        if self.request.retries >= self.max_retries:
            log.warning("reprocess_published_gave_up", document_id=document_id)
            return "failed"
        raise self.retry(exc=exc, countdown=backoff_seconds(self.request.retries)) from exc
    except Exception:
        log.exception("reprocess_published_crashed", document_id=document_id)
        return "failed"


async def run_sweep_stuck() -> dict[str, int]:
    from redis.asyncio import Redis

    from app.core.security import utcnow
    from app.services.rag.ingestion.ingest_queue import CeleryIngestQueue

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        return await _with_session(
            lambda session: ingest.sweep_stuck(session, CeleryIngestQueue(), redis, utcnow())
        )
    finally:
        await redis.aclose()


@celery_app.task(name="documents.sweep_stuck")
def sweep_stuck_documents() -> dict[str, int]:
    """Every 15 minutes (9C2 QA8): documents stuck in "processing"."""
    return asyncio.run(run_sweep_stuck())
