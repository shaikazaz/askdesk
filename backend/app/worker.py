"""Celery app for background jobs (document ingestion, emails, retention).

Start a worker with:  celery -A app.worker.celery_app worker --concurrency=1
"""

from celery import Celery, signals
from celery.schedules import crontab

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging


def make_celery(settings: Settings | None = None) -> Celery:
    settings = settings or get_settings()
    app = Celery(
        "askdesk",
        broker=settings.REDIS_URL,
        include=["app.tasks.email", "app.tasks.ingest", "app.tasks.retention"],
    )
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],  # never unpickle data from the broker
        result_backend=None,  # results are written to Postgres by the tasks themselves
        task_ignore_result=True,
        task_acks_late=True,  # a job is re-queued if the worker dies mid-task
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,  # one job at a time: low memory
        broker_connection_retry_on_startup=True,
        timezone="Asia/Kolkata",
        enable_utc=True,
        worker_hijack_root_logger=False,
        # SPEC I4: retention jobs. Beat runs inside the single worker (`worker --beat`,
        # DECISIONS D34); the times are Asia/Kolkata (the timezone above).
        beat_schedule={
            "retention-daily": {"task": "retention.daily", "schedule": crontab(hour=3, minute=0)},
            "retention-guests": {"task": "retention.guests", "schedule": crontab(minute=15)},
            # 9C2 QA8: documents stuck in "processing" (a lost job)
            "stuck-documents": {
                "task": "documents.sweep_stuck",
                "schedule": crontab(minute="*/15"),
            },
            # 9C C9: coordinator replies whose email was never confirmed
            "escalation-emails": {
                "task": "escalations.retry_emails",
                "schedule": crontab(minute=45),
            },
        },
    )
    return app


celery_app = make_celery()


@signals.setup_logging.connect
def _use_json_logs(**_kwargs) -> None:
    # Having a receiver here stops Celery from installing its own text log format.
    configure_logging(get_settings().LOG_LEVEL)


@celery_app.task(name="system.ping")
def ping() -> str:
    """Smoke-test task: proves the worker receives and runs jobs."""
    return "pong"
