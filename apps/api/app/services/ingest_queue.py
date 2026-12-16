"""How the API hands a document to the Celery worker. Tests swap in RecordingIngestQueue."""

import asyncio
import uuid
from typing import Protocol

from fastapi import Request


class IngestQueue(Protocol):
    async def enqueue(self, document_id: uuid.UUID) -> None: ...


class CeleryIngestQueue:
    async def enqueue(self, document_id: uuid.UUID) -> None:
        from app.tasks.ingest import ingest_document_task  # imported late: loads Celery

        # .delay() talks to Redis with a blocking client, so keep it off the event loop.
        await asyncio.to_thread(ingest_document_task.delay, str(document_id))


class RecordingIngestQueue:
    """Test double: remembers queued ids instead of running Celery."""

    def __init__(self, *, fail: bool = False) -> None:
        self.queued: list[uuid.UUID] = []
        self.fail = fail

    async def enqueue(self, document_id: uuid.UUID) -> None:
        if self.fail:
            raise ConnectionError("queue is down")
        self.queued.append(document_id)


def get_ingest_queue(request: Request) -> IngestQueue:
    return request.app.state.ingest_queue
