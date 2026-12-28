"""Reprocess documents from the command line (an admin tool, like app.seed).

Puts every failed (or draft) document of one workspace back into processing and queues the
Celery ingest job, exactly like pressing "Reprocess" on each one. Ingestion is idempotent,
so running this twice is safe. It prints ids, statuses and counts, never document text.

    docker compose exec api python -m app.reprocess --workspace cse --status failed --wait

--status published reprocesses PUBLISHED documents in place (SPEC D9): they stay published
and searchable, and their new chunks swap in when ready. Each one is audited
("reprocess_published", no user: the command line), like the admin button.
"""

import argparse
import asyncio
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.database.session import make_engine, make_sessionmaker
from app.models import Document, Workspace
from app.services import audit
from app.services.documents.document_states import change_status, new_job_token

REPROCESSABLE = ("failed", "draft")
Enqueue = Callable[[uuid.UUID], Awaitable[None]]


async def reprocess_published(
    session: AsyncSession, workspace_slug: str, enqueue: Enqueue
) -> list[uuid.UUID]:
    """Audit and queue every published document of the workspace for in-place reprocessing."""
    workspace = await session.scalar(select(Workspace).where(Workspace.slug == workspace_slug))
    if workspace is None:
        raise ReprocessError(f"no workspace {workspace_slug!r}")
    docs = list(
        (
            await session.execute(
                select(Document)
                .where(Document.workspace_id == workspace.id, Document.status == "published")
                .order_by(Document.created_at, Document.id)
            )
        ).scalars()
    )
    for doc in docs:
        new_job_token(doc)  # 9C2 DO9: only this newest request may swap the chunks
        audit.record(
            session,
            workspace_id=workspace.id,
            actor_user_id=None,
            action="reprocess_published",
            target_type="document",
            target_id=doc.id,
            details={"title": doc.title, "version": doc.version, "by": "command line"},
        )
    await session.commit()
    for doc in docs:
        await enqueue(doc.id)
    return [d.id for d in docs]


class ReprocessError(Exception):
    pass


async def reprocess(
    session: AsyncSession, workspace_slug: str, status: str, enqueue: Enqueue
) -> list[uuid.UUID]:
    """Move the workspace's `status` documents to processing, commit, then queue each one."""
    if status not in REPROCESSABLE:
        raise ReprocessError(f"status must be one of {REPROCESSABLE}")
    workspace = await session.scalar(select(Workspace).where(Workspace.slug == workspace_slug))
    if workspace is None:
        raise ReprocessError(f"no workspace {workspace_slug!r}")
    docs = (
        await session.execute(
            select(Document)
            .where(Document.workspace_id == workspace.id, Document.status == status)
            .order_by(Document.created_at, Document.id)
            .with_for_update()
        )
    ).scalars()
    ids = []
    for doc in docs:
        change_status(doc, "processing")
        doc.failure_reason = None
        ids.append(doc.id)
    await session.commit()  # commit first, so the worker always finds the rows
    for doc_id in ids:
        await enqueue(doc_id)
    return ids


async def statuses(session: AsyncSession, ids: list[uuid.UUID]) -> Counter[str]:
    rows = await session.execute(
        select(Document.status)
        .where(Document.id.in_(ids))
        .execution_options(populate_existing=True)
    )
    return Counter(rows.scalars())


async def _main(args: argparse.Namespace) -> int:
    from app.services.rag.ingestion.ingest_queue import CeleryIngestQueue

    engine = make_engine(get_settings().DATABASE_URL)
    queue = CeleryIngestQueue()
    try:
        async with make_sessionmaker(engine)() as session:
            if args.status == "published":
                ids = await reprocess_published(
                    session, args.workspace, queue.enqueue_reprocess_published
                )
                print(f"queued {len(ids)} published documents (they stay published)")
                return 0
            ids = await reprocess(session, args.workspace, args.status, queue.enqueue)
            print(f"queued {len(ids)} {args.status} documents")
            if not ids or not args.wait:
                return 0
            end = time.monotonic() + args.timeout
            while True:
                counts = await statuses(session, ids)
                await session.commit()
                print("  " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
                if not counts.get("processing") or time.monotonic() > end:
                    break
                await asyncio.sleep(10)
            for doc in (
                await session.execute(
                    select(Document).where(Document.id.in_(ids)).order_by(Document.created_at)
                )
            ).scalars():
                reason = f"  ({doc.failure_reason})" if doc.failure_reason else ""
                print(f"{doc.id}  {doc.status:<10} pages={doc.page_count}  {doc.title}{reason}")
    except ReprocessError as exc:
        print(f"Error: {exc}")
        return 1
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--status", choices=(*REPROCESSABLE, "published"), default="failed")
    parser.add_argument("--wait", action="store_true", help="wait and show the results")
    parser.add_argument("--timeout", type=float, default=1800, help="seconds to wait at most")
    return asyncio.run(_main(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
