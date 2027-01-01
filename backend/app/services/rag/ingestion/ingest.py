"""Ingestion of one document: file -> text -> chunks -> embeddings -> draft (SPEC C1-C5, B7).

Idempotent: it only works on a document in "processing", and it replaces all of that
document's chunks and sets "draft" in ONE transaction. Running it twice (a Celery retry,
a worker crash, a double click on Reprocess) gives the same result as running it once.

The slow part (parsing and embedding) runs with no transaction open, so no lock is held
for minutes. The final write locks the row and checks it is still the same job.

Parsing runs in the calling thread on purpose: in the Celery worker that lets the soft
time limit interrupt it (a background thread could not be interrupted).
"""

import datetime as dt
import math
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.models import Chunk, Document, Workspace
from app.providers.base import Embedder, EmbeddingError, EmbeddingUnavailable
from app.services import audit
from app.services.documents.document_states import change_status, new_job_token
from app.services.documents.storage import Storage, StorageError
from app.services.rag.chunking.chunking import ChunkDraft, build_embed_text, chunk_blocks
from app.services.rag.extraction import quality
from app.services.rag.extraction.ocr import make_ocr
from app.services.rag.extraction.parsing import OcrEngine, ParseError, parse_document
from app.services.rag.preprocessing.pii import compile_roll_pattern, find_personal_data
from app.services.rag.query.vocabulary import refresh_vocabulary

log = get_logger("app.services.rag.ingestion.ingest")

TIMEOUT_REASON = "Processing took longer than 5 minutes. Try a smaller file, then Reprocess."
FILE_MISSING_REASON = "The stored file is missing. Delete this document and upload it again."
INTERNAL_REASON = "Something went wrong while processing. Press Reprocess to try again."
CRASHED_REASON = (
    "Processing stopped twice (the file may be too large or damaged). "
    "Try a smaller or re-saved file, then Reprocess."
)
TOO_LITTLE_TEXT = (
    "Too little text was found: every page has fewer than 12 real words (a logo or a blank scan)."
)
DEFAULT_OCR = object()  # "use the OCR engine from settings"


def unavailable_reason(tries: int) -> str:
    return (
        f"The embedding service (Ollama) could not be reached after {tries} tries. "
        "Check that Ollama is running, then press Reprocess."
    )


class TransientIngestError(Exception):
    """Worth retrying later (the embedding service is down or busy)."""


@dataclass(frozen=True)
class Prepared:
    chunks: list[ChunkDraft]
    embed_texts: list[str]
    page_count: int | None
    pii: dict[str, Any] | None
    pages_without_text: int
    ocr_pages: int = 0
    extraction: dict[str, Any] | None = None  # D106: the status of the pages


def prepare(
    data: bytes,
    mime_type: str,
    *,
    title: str,
    doc_date: dt.date | None,
    roll_pattern: object,
    settings: Settings,
    ocr: OcrEngine | None = None,
) -> Prepared:
    """CPU part: parse (with OCR for scanned pages), check for personal data, chunk and build
    embed_text. Raises ParseError."""
    parsed = parse_document(data, mime_type, ocr=ocr)
    pii = find_personal_data(parsed.full_text(), compile_roll_pattern(roll_pattern))
    chunks = chunk_blocks(
        parsed.blocks,
        max_tokens=settings.CHUNK_TOKENS,
        overlap_tokens=settings.CHUNK_OVERLAP_TOKENS,
        min_words=settings.CHUNK_MIN_WORDS,
        table_rows=settings.TABLE_ROW_CHUNKS,
    )
    if not chunks:  # every page had fewer than CHUNK_MIN_WORDS real words
        raise ParseError(TOO_LITTLE_TEXT)
    texts = [
        build_embed_text(title, doc_date, c.section, c.content, c.table_header, c.table_title)
        for c in chunks
    ]
    searched = {c.page for c in chunks}
    for report in parsed.reports:
        if report.page not in searched and any(
            b.page == report.page and b.text.strip() for b in parsed.blocks
        ):
            report.add(quality.INCOMPLETE, "Too little text on this page: it is not searched.")
    return Prepared(
        chunks,
        texts,
        parsed.page_count,
        pii,
        parsed.pages_without_text,
        parsed.ocr_pages,
        quality.summary(parsed.reports),
    )


class _Any:
    """No token check (the sweep, the queue-down path, tests that call mark_failed directly)."""


ANY_JOB = _Any()


async def read_job_token(session: AsyncSession, document_id: uuid.UUID) -> uuid.UUID | None:
    """9C2 DO9: the token of the newest (re)process, read when a job starts."""
    token = await session.scalar(
        select(Document.processing_token).where(Document.id == document_id)
    )
    await session.commit()
    return token


async def _lock_processing(
    session: AsyncSession,
    document_id: uuid.UUID,
    storage_key: str | None = None,
    token: uuid.UUID | _Any | None = ANY_JOB,
) -> Document | None:
    doc = (
        await session.execute(
            select(Document)
            .where(Document.id == document_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if doc is None or doc.status != "processing":
        return None
    if storage_key is not None and doc.storage_key != storage_key:
        return None
    if not isinstance(token, _Any) and doc.processing_token != token:
        return None  # a newer (re)process owns the document now (9C2 DO9)
    return doc


async def mark_failed(
    session: AsyncSession,
    document_id: uuid.UUID,
    reason: str,
    *,
    token: uuid.UUID | _Any | None = ANY_JOB,
) -> bool:
    """processing -> failed with a reason staff can read. False if there was nothing to do,
    or if a newer job owns the document (`token` is the failing job's token)."""
    doc = await _lock_processing(session, document_id, token=token)
    if doc is None:
        await session.commit()
        return False
    await session.execute(delete(Chunk).where(Chunk.document_id == doc.id))
    change_status(doc, "failed")
    doc.failure_reason = reason[:1000]
    await session.commit()
    log.info("ingest_failed", document_id=str(document_id), reason=reason)
    return True


async def ingest_document(
    session: AsyncSession,
    *,
    document_id: uuid.UUID,
    storage: Storage,
    embedder: Embedder,
    settings: Settings,
    ocr: OcrEngine | object | None = DEFAULT_OCR,
    token: uuid.UUID | _Any | None = ANY_JOB,
) -> str:
    """Returns "draft", "failed" or "skipped". Raises TransientIngestError to ask for a retry.
    ocr: the OCR engine (default: Tesseract from settings; None turns OCR off).
    token: the job token the task read when it started (default: read it now)."""
    doc = await session.get(Document, document_id, populate_existing=True)
    if doc is None or doc.status != "processing":
        log.info("ingest_skipped", document_id=str(document_id))
        return "skipped"
    if isinstance(token, _Any):
        token = doc.processing_token
    if doc.processing_token != token:
        await session.commit()
        log.info("ingest_skipped_newer_job", document_id=str(document_id))
        return "skipped"
    workspace = await session.get(Workspace, doc.workspace_id)
    key, mime, title, doc_date = doc.storage_key, doc.mime_type, doc.title, doc.doc_date
    roll_pattern = (workspace.settings if workspace else {}).get("roll_number_pattern")
    await session.commit()  # end the read transaction before the slow work

    try:
        data = storage.read(key)
    except StorageError:
        await mark_failed(session, document_id, FILE_MISSING_REASON, token=token)
        return "failed"
    try:
        prepared = prepare(
            data,
            mime,
            title=title,
            doc_date=doc_date,
            roll_pattern=roll_pattern,
            settings=settings,
            ocr=make_ocr(settings) if ocr is DEFAULT_OCR else ocr,  # type: ignore[arg-type]
        )
    except ParseError as exc:
        await mark_failed(session, document_id, str(exc), token=token)
        return "failed"
    del data

    try:
        vectors = await embedder.embed(prepared.embed_texts)
    except EmbeddingUnavailable as exc:
        raise TransientIngestError(str(exc)) from exc
    except EmbeddingError as exc:
        await mark_failed(session, document_id, f"Embedding failed: {exc}", token=token)
        return "failed"

    doc = await _lock_processing(session, document_id, key, token)
    if doc is None:  # deleted, or handled by another run while we worked
        await session.commit()
        return "skipped"
    await session.execute(delete(Chunk).where(Chunk.document_id == doc.id))
    session.add_all(
        Chunk(
            workspace_id=doc.workspace_id,
            document_id=doc.id,
            chunk_index=i,
            content=c.content,
            embed_text=text,
            page=c.page,
            section=c.section,
            token_count=c.token_count,
            is_ocr=c.is_ocr,
            embedding=vector,
        )
        for i, (c, text, vector) in enumerate(
            zip(prepared.chunks, prepared.embed_texts, vectors, strict=True)
        )
    )
    doc.page_count = prepared.page_count
    # 9C2 DO6: a confirmation covers only the findings a person saw; new findings after a
    # re-run need a new confirmation before publishing.
    confirmed = doc.pii_findings if doc.pii_confirmed_at is not None else None
    if not personal_data_covered(confirmed, prepared.pii):
        doc.pii_confirmed_at = None
        doc.pii_confirmed_by = None
    doc.extraction = prepared.extraction
    doc.pii_findings = prepared.pii
    doc.failure_reason = None
    change_status(doc, "draft")
    await session.commit()
    log.info(
        "ingest_done",
        document_id=str(document_id),
        chunks=len(prepared.chunks),
        pages=prepared.page_count,
        pages_without_text=prepared.pages_without_text,
        ocr_pages=prepared.ocr_pages,
        personal_data=bool(prepared.pii),
        page_status=(prepared.extraction or {}).get("counts"),
    )
    return "draft"


# --- reprocess a PUBLISHED document in place (SPEC D9) --------------------------------------


def personal_data_covered(old: dict[str, Any] | None, new: dict[str, Any] | None) -> bool:
    """True if the new parse finds no personal data beyond what staff already confirmed
    for this document (SPEC B7): every kind counted at most as often as before."""
    if not new:
        return True
    if not old:
        return False
    old_counts, new_counts = old.get("counts", {}), new.get("counts", {})
    return all(count <= old_counts.get(kind, 0) for kind, count in new_counts.items())


STUCK_AFTER = dt.timedelta(minutes=30)
STUCK_REASON = (
    "Processing stopped and did not come back (the worker restarted). Press Reprocess to try again."
)


async def sweep_stuck(session: AsyncSession, queue, redis, now: dt.datetime) -> dict[str, int]:
    """9C2 QA8: a document stuck in "processing" for 30 minutes lost its job (the worker
    restarted, Redis lost its queue). It is queued again once; if it is still stuck 30
    minutes later it is marked failed with a reason, so it never hangs for ever."""
    stuck = (
        await session.scalars(
            select(Document).where(
                Document.status == "processing", Document.updated_at < now - STUCK_AFTER
            )
        )
    ).all()
    counts = {"requeued": 0, "failed": 0}
    for doc in stuck:
        if await redis.set(f"ingest:swept:{doc.id}", "1", ex=86400, nx=True):
            doc.updated_at = now  # the next sweep waits another 30 minutes
            new_job_token(doc)  # DO9: a lost job that is still alive can't write it any more
            await session.commit()
            await queue.enqueue(doc.id)
            counts["requeued"] += 1
        else:
            doc.failure_reason = STUCK_REASON
            change_status(doc, "failed")
            await session.commit()
            counts["failed"] += 1
    if stuck:
        log.warning("stuck_documents_swept", **counts)
    return counts


REPROCESS_NOTES = {
    "failed": "The last reprocess could not read or embed the file; the old text still answers.",
    "personal_data": (
        "The last reprocess found personal data that was never confirmed; the old text still "
        "answers. Upload a cleaned version."
    ),
}


async def _note_reprocess(session: AsyncSession, document_id: uuid.UUID, result: str) -> None:
    """9C2 DO11: a published reprocess that changed nothing was only logged; the admin saw
    nothing. The document now carries a note (shown on its page) and the audit log a row."""
    doc = await session.get(Document, document_id, populate_existing=True)
    if doc is not None and doc.status == "published":
        doc.failure_reason = REPROCESS_NOTES.get(result)
        audit.record(
            session,
            workspace_id=doc.workspace_id,
            actor_user_id=None,
            action="reprocess_published_result",
            target_type="document",
            target_id=doc.id,
            details={"result": result},
        )
    await session.commit()


async def _unchanged_pieces(
    session: AsyncSession, document_id: uuid.UUID, prepared: Prepared
) -> dict[int, tuple[uuid.UUID, Any]]:
    """{place in the new list: (id, vector)} of the stored pieces with the same text, page and
    title line. Every stored piece is used once."""
    stored = await session.execute(
        select(Chunk.id, Chunk.embedding, Chunk.content, Chunk.embed_text, Chunk.page)
        .where(Chunk.document_id == document_id, Chunk.embedding.is_not(None))
        .order_by(Chunk.chunk_index)
    )
    free: dict[tuple, list] = {}
    for chunk_id, vector, *same in stored:
        free.setdefault(tuple(same), []).append((chunk_id, vector))
    kept = {}
    for i, (c, text) in enumerate(zip(prepared.chunks, prepared.embed_texts, strict=True)):
        if found := free.get((c.content, text, c.page)):
            kept[i] = found.pop(0)
    return kept


async def _same_model(embedder: Embedder, prepared: Prepared, kept: dict) -> bool:
    """Were the stored vectors made by today's embedding model? One of them is made again."""
    i, (_, old) = next(iter(kept.items()))
    (now,) = await embedder.embed([prepared.embed_texts[i]])
    dot = sum(float(a) * float(b) for a, b in zip(old, now, strict=True))
    size = math.hypot(*map(float, old)) * math.hypot(*map(float, now))
    return size > 0 and dot / size > 0.99


async def reingest_published(
    session: AsyncSession,
    *,
    document_id: uuid.UUID,
    storage: Storage,
    embedder: Embedder,
    settings: Settings,
    ocr: OcrEngine | object | None = DEFAULT_OCR,
) -> str:
    """Parse, chunk and embed a published document again with the current rules, then swap
    its chunks in ONE transaction. Until the swap the document stays published and its old
    chunks keep answering questions; if anything goes wrong the old chunks simply stay.

    Returns "swapped", "skipped" (not published any more, or changed meanwhile), "failed"
    (file missing, unreadable, embedding error: old chunks kept) or "personal_data" (the
    new parse finds personal data staff never confirmed: old chunks kept, see SPEC B7).
    Raises TransientIngestError when Ollama is down, to ask for a retry."""
    doc = await session.get(Document, document_id, populate_existing=True)
    if doc is None or doc.status != "published":
        await session.commit()
        return "skipped"
    workspace = await session.get(Workspace, doc.workspace_id)
    key, mime, title, doc_date = doc.storage_key, doc.mime_type, doc.title, doc.doc_date
    token = doc.processing_token  # DO9: only the newest reprocess request may swap
    confirmed_pii = doc.pii_findings if doc.pii_confirmed_at is not None else None
    roll_pattern = (workspace.settings if workspace else {}).get("roll_number_pattern")
    await session.commit()  # no transaction is open during the slow work

    log_ctx = {"document_id": str(document_id)}
    try:
        prepared = prepare(
            storage.read(key),
            mime,
            title=title,
            doc_date=doc_date,
            roll_pattern=roll_pattern,
            settings=settings,
            ocr=make_ocr(settings) if ocr is DEFAULT_OCR else ocr,  # type: ignore[arg-type]
        )
    except (StorageError, ParseError) as exc:
        log.warning("reprocess_published_failed", reason=type(exc).__name__, **log_ctx)
        await _note_reprocess(session, document_id, "failed")
        return "failed"
    # D107: a piece that did not change keeps its id and its vector: citations of old answers
    # still open, and nothing is embedded twice
    kept = await _unchanged_pieces(session, document_id, prepared)
    await session.commit()
    try:
        if kept and not await _same_model(embedder, prepared, kept):
            kept = {i: (chunk_id, None) for i, (chunk_id, _) in kept.items()}
        new = [i for i in range(len(prepared.chunks)) if i not in kept or kept[i][1] is None]
        embedded = await embedder.embed([prepared.embed_texts[i] for i in new]) if new else []
    except EmbeddingUnavailable as exc:
        raise TransientIngestError(str(exc)) from exc
    except EmbeddingError:
        log.warning("reprocess_published_failed", reason="embedding", **log_ctx)
        await _note_reprocess(session, document_id, "failed")
        return "failed"
    if not personal_data_covered(confirmed_pii, prepared.pii):
        log.warning("reprocess_published_personal_data", **log_ctx)
        await _note_reprocess(session, document_id, "personal_data")
        return "personal_data"

    doc = (
        await session.execute(
            select(Document)
            .where(Document.id == document_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if (
        doc is None
        or doc.status != "published"
        or doc.storage_key != key
        or doc.processing_token != token
    ):
        await session.commit()  # unpublished, replaced, deleted or asked again meanwhile
        return "skipped"
    old = await session.scalar(
        select(func.count()).select_from(Chunk).where(Chunk.document_id == doc.id)
    )
    pieces = kept | {
        i: (kept[i][0] if i in kept else uuid.uuid4(), vector)
        for i, vector in zip(new, embedded, strict=True)
    }
    await session.execute(delete(Chunk).where(Chunk.document_id == doc.id))
    session.add_all(
        Chunk(
            id=pieces[i][0],
            workspace_id=doc.workspace_id,
            document_id=doc.id,
            chunk_index=i,
            content=c.content,
            embed_text=text,
            page=c.page,
            section=c.section,
            token_count=c.token_count,
            is_ocr=c.is_ocr,
            embedding=pieces[i][1],
        )
        for i, (c, text) in enumerate(zip(prepared.chunks, prepared.embed_texts, strict=True))
    )
    doc.page_count = prepared.page_count
    doc.extraction = prepared.extraction
    doc.failure_reason = None  # an earlier reprocess note is no longer true (DO11)
    audit.record(
        session,
        workspace_id=doc.workspace_id,
        actor_user_id=None,
        action="reprocess_published_result",
        target_type="document",
        target_id=doc.id,
        details={
            "result": "swapped",
            "old_chunks": old,
            "chunks": len(prepared.chunks),
            "unchanged": len(kept),
        },
    )
    await session.flush()
    await refresh_vocabulary(session, doc.workspace_id)  # SPEC D7
    await session.commit()
    log.info("reprocess_published_done", old_chunks=old, chunks=len(prepared.chunks), **log_ctx)
    return "swapped"
