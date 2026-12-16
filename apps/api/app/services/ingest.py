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
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.ingest.chunking import ChunkDraft, build_embed_text, chunk_blocks
from app.ingest.ocr import make_ocr
from app.ingest.parsing import OcrEngine, ParseError, parse_document
from app.ingest.pii import compile_roll_pattern, find_personal_data
from app.models import Chunk, Document, Workspace
from app.providers.base import Embedder, EmbeddingError, EmbeddingUnavailable
from app.services.document_states import change_status
from app.services.storage import Storage, StorageError

log = get_logger("app.services.ingest")

TIMEOUT_REASON = "Processing took longer than 5 minutes. Try a smaller file, then Reprocess."
FILE_MISSING_REASON = "The stored file is missing. Delete this document and upload it again."
INTERNAL_REASON = "Something went wrong while processing. Press Reprocess to try again."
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
    )
    if not chunks:  # every page had fewer than CHUNK_MIN_WORDS real words
        raise ParseError(TOO_LITTLE_TEXT)
    texts = [build_embed_text(title, doc_date, c.section, c.content) for c in chunks]
    return Prepared(
        chunks, texts, parsed.page_count, pii, parsed.pages_without_text, parsed.ocr_pages
    )


async def _lock_processing(
    session: AsyncSession, document_id: uuid.UUID, storage_key: str | None = None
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
    return doc


async def mark_failed(session: AsyncSession, document_id: uuid.UUID, reason: str) -> bool:
    """processing -> failed with a reason staff can read. False if there was nothing to do."""
    doc = await _lock_processing(session, document_id)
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
) -> str:
    """Returns "draft", "failed" or "skipped". Raises TransientIngestError to ask for a retry.
    ocr: the OCR engine (default: Tesseract from settings; None turns OCR off)."""
    doc = await session.get(Document, document_id, populate_existing=True)
    if doc is None or doc.status != "processing":
        log.info("ingest_skipped", document_id=str(document_id))
        return "skipped"
    workspace = await session.get(Workspace, doc.workspace_id)
    key, mime, title, doc_date = doc.storage_key, doc.mime_type, doc.title, doc.doc_date
    roll_pattern = (workspace.settings if workspace else {}).get("roll_number_pattern")
    await session.commit()  # end the read transaction before the slow work

    try:
        data = storage.read(key)
    except StorageError:
        await mark_failed(session, document_id, FILE_MISSING_REASON)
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
        await mark_failed(session, document_id, str(exc))
        return "failed"
    del data

    try:
        vectors = await embedder.embed(prepared.embed_texts)
    except EmbeddingUnavailable as exc:
        raise TransientIngestError(str(exc)) from exc
    except EmbeddingError as exc:
        await mark_failed(session, document_id, f"Embedding failed: {exc}")
        return "failed"

    doc = await _lock_processing(session, document_id, key)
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
    )
    return "draft"
