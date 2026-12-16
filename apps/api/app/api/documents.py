"""Staff document management (SPEC B1-B7). Staff and admins only; members and guests get 403.

Every query is filtered by the caller's workspace: a document of another workspace gets
the same 404 as one that does not exist (SPEC A1).

Lifecycle: upload -> processing -> (Celery) -> draft -> publish. A revised file is uploaded
as a new version of the same group; publishing it replaces the old version (SPEC B5).

These endpoints manage documents in every status, so they don't use the permission filter
(app.services.permissions): that filter is for search and answers, where members read.
"""

import asyncio
import datetime as dt
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, SessionDep, SettingsDep, require_roles
from app.core.config import Settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import Chunk, Document, VerifiedAnswer, VerifiedAnswerSource
from app.services import audit
from app.services.document_states import InvalidStatusChange, change_status
from app.services.files import CheckedFile, FileRejected, check_upload
from app.services.ingest_queue import IngestQueue, get_ingest_queue
from app.services.storage import Storage, get_storage

router = APIRouter(prefix="/documents", tags=["documents"])
log = get_logger("app.api.documents")

StaffDep = Annotated[CurrentUser, Depends(require_roles("staff", "admin"))]
QueueDep = Annotated[IngestQueue, Depends(get_ingest_queue)]
StorageDep = Annotated[Storage, Depends(get_storage)]
Visibility = Literal["everyone", "staff"]
Status = Literal["processing", "draft", "failed", "published", "replaced", "unpublished"]

NOT_FOUND = "Document not found."
QUEUE_DOWN_REASON = "Could not start processing (the job queue is down). Press Reprocess."
REVIEW_STATUSES = ("approved", "proposed")  # verified answers that must be checked again


class DocumentOut(BaseModel):
    id: uuid.UUID
    version_group_id: uuid.UUID
    version: int
    title: str
    original_filename: str
    mime_type: str
    size_bytes: int
    page_count: int | None
    status: Status
    visibility: Visibility
    doc_date: dt.date | None
    failure_reason: str | None
    personal_data: dict[str, Any] | None = Field(
        description="Personal data found while processing: counts and masked samples (SPEC B7)."
    )
    personal_data_confirmed_at: dt.datetime | None
    created_at: dt.datetime
    published_at: dt.datetime | None
    chunk_count: int | None = None


class DocumentPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    visibility: Visibility | None = None
    doc_date: dt.date | None = None


class ChunkOut(BaseModel):
    chunk_index: int
    page: int | None
    section: str | None
    token_count: int
    content: str
    embed_text: str
    has_embedding: bool
    is_ocr: bool  # read by OCR from a scanned page (SPEC C6)


def _out(doc: Document, chunk_count: int | None = None) -> DocumentOut:
    return DocumentOut(
        id=doc.id,
        version_group_id=doc.version_group_id,
        version=doc.version,
        title=doc.title,
        original_filename=doc.original_filename,
        mime_type=doc.mime_type,
        size_bytes=doc.size_bytes,
        page_count=doc.page_count,
        status=doc.status,  # type: ignore[arg-type]
        visibility=doc.visibility,  # type: ignore[arg-type]
        doc_date=doc.doc_date,
        failure_reason=doc.failure_reason,
        personal_data=doc.pii_findings,
        personal_data_confirmed_at=doc.pii_confirmed_at,
        created_at=doc.created_at,
        published_at=doc.published_at,
        chunk_count=chunk_count,
    )


# --- helpers -------------------------------------------------------------------------------


async def _get_doc(
    session: AsyncSession, current: CurrentUser, document_id: uuid.UUID, *, lock: bool = False
) -> Document:
    query = select(Document).where(
        Document.id == document_id, Document.workspace_id == current.workspace_id
    )
    if lock:
        query = query.with_for_update()
    doc = (
        await session.execute(query.execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if doc is None:
        raise AppError(404, "not_found", NOT_FOUND)
    return doc


async def _lock_group(
    session: AsyncSession, current: CurrentUser, version_group_id: uuid.UUID
) -> list[Document]:
    """Lock every version of one document (always in id order, so two requests can't
    deadlock). Publishing and new versions of the same group then run one at a time."""
    rows = await session.execute(
        select(Document)
        .where(
            Document.workspace_id == current.workspace_id,
            Document.version_group_id == version_group_id,
        )
        .order_by(Document.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def _chunk_count(session: AsyncSession, doc: Document) -> int:
    count = await session.scalar(
        select(func.count()).select_from(Chunk).where(Chunk.document_id == doc.id)
    )
    return count or 0


async def _read_upload(file: UploadFile, settings: Settings) -> CheckedFile:
    max_bytes = settings.UPLOAD_MAX_MB * 1024 * 1024
    data = await file.read(max_bytes + 1)  # one byte more than allowed shows it is too big
    try:
        return await asyncio.to_thread(
            check_upload,
            data,
            file.filename,
            max_bytes=max_bytes,
            max_pages=settings.UPLOAD_MAX_PAGES,
        )
    except FileRejected as exc:
        raise AppError(exc.status_code, exc.code, exc.message) from None


async def _refuse_duplicate(session: AsyncSession, current: CurrentUser, sha256: str) -> None:
    existing = await session.scalar(
        select(Document.title).where(
            Document.workspace_id == current.workspace_id, Document.sha256 == sha256
        )
    )
    if existing is not None:
        raise AppError(
            409, "duplicate_file", f'This file has already been uploaded as "{existing}".'
        )


def _new_document(
    current: CurrentUser,
    storage: Storage,
    checked: CheckedFile,
    *,
    title: str | None,
    visibility: str,
    doc_date: dt.date | None,
    version_group_id: uuid.UUID,
    version: int,
) -> Document:
    default_title = checked.filename.rsplit(".", 1)[0].replace("_", " ").strip()
    return Document(
        id=uuid.uuid4(),
        workspace_id=current.workspace_id,
        version_group_id=version_group_id,
        version=version,
        title=((title or "").strip() or default_title or "Untitled")[:300],
        original_filename=checked.filename,
        storage_key=storage.new_key(),
        mime_type=checked.mime_type,
        size_bytes=len(checked.data),
        sha256=checked.sha256,
        page_count=checked.page_count,
        status="processing",
        visibility=visibility,
        doc_date=doc_date,
        uploaded_by=current.user.id,
    )


async def _queue(session: AsyncSession, queue: IngestQueue, doc: Document) -> None:
    """Queue after the commit, so the worker always finds the row. If the queue is down,
    the document becomes failed with a clear reason instead of staying "processing"."""
    try:
        await queue.enqueue(doc.id)
    except Exception:
        log.exception("ingest_queue_failed", document_id=str(doc.id))
        locked = await session.get(Document, doc.id, with_for_update=True, populate_existing=True)
        if locked is not None and locked.status == "processing":
            change_status(locked, "failed")
            locked.failure_reason = QUEUE_DOWN_REASON
            await session.commit()


async def _store_and_queue(
    session: AsyncSession, storage: Storage, queue: IngestQueue, doc: Document, data: bytes
) -> DocumentOut:
    """Save the file, insert the row, commit, then queue ingestion. If the row can't be
    saved, the file is removed again (no orphan files)."""
    await asyncio.to_thread(storage.save, doc.storage_key, data)
    try:
        session.add(doc)
        await session.commit()
    except IntegrityError:  # the same file uploaded twice at the same moment
        await session.rollback()
        await asyncio.to_thread(storage.delete, doc.storage_key)
        raise AppError(409, "duplicate_file", "This file has already been uploaded.") from None
    except BaseException:
        await asyncio.to_thread(storage.delete, doc.storage_key)
        raise
    await _queue(session, queue, doc)
    await session.refresh(doc)
    return _out(doc)


async def _mark_linked_answers(
    session: AsyncSession, current: CurrentUser, doc: Document, reason: str
) -> int:
    """Verified answers that rely on `doc` must be checked again (SPEC B5, F4)."""
    result = await session.execute(
        update(VerifiedAnswer)
        .where(
            VerifiedAnswer.workspace_id == current.workspace_id,
            VerifiedAnswer.status.in_(REVIEW_STATUSES),
            VerifiedAnswer.id.in_(
                select(VerifiedAnswerSource.verified_answer_id).where(
                    VerifiedAnswerSource.document_id == doc.id,
                    VerifiedAnswerSource.workspace_id == current.workspace_id,
                )
            ),
        )
        .values(status="needs_review", review_reason=reason)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0  # type: ignore[attr-defined]


# --- endpoints -----------------------------------------------------------------------------


@router.post("", status_code=status.HTTP_201_CREATED, response_model=DocumentOut)
async def upload_document(
    current: StaffDep,
    session: SessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    queue: QueueDep,
    file: Annotated[UploadFile, File(description="PDF or DOCX, up to 20 MB and 300 pages")],
    title: Annotated[str | None, Form(max_length=300)] = None,
    visibility: Annotated[Visibility, Form()] = "everyone",
    doc_date: Annotated[dt.date | None, Form(description="YYYY-MM-DD; needed to publish")] = None,
) -> DocumentOut:
    """Upload a new document (SPEC B1). It is processed in the background, then becomes a
    draft (or failed, with a reason)."""
    checked = await _read_upload(file, settings)
    await _refuse_duplicate(session, current, checked.sha256)
    doc = _new_document(
        current,
        storage,
        checked,
        title=title,
        visibility=visibility,
        doc_date=doc_date,
        version_group_id=uuid.uuid4(),
        version=1,
    )
    return await _store_and_queue(session, storage, queue, doc, checked.data)


@router.post(
    "/{document_id}/versions", status_code=status.HTTP_201_CREATED, response_model=DocumentOut
)
async def upload_new_version(
    document_id: uuid.UUID,
    current: StaffDep,
    session: SessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    queue: QueueDep,
    file: Annotated[UploadFile, File(description="The revised PDF or DOCX")],
    title: Annotated[str | None, Form(max_length=300)] = None,
    visibility: Annotated[Visibility | None, Form()] = None,
    doc_date: Annotated[dt.date | None, Form(description="YYYY-MM-DD; needed to publish")] = None,
) -> DocumentOut:
    """Upload a revised file as the next version of a document (SPEC B5). The old version
    stays live until the new one is published. Title and visibility default to the old ones."""
    base = await _get_doc(session, current, document_id)
    checked = await _read_upload(file, settings)
    await _refuse_duplicate(session, current, checked.sha256)
    group = await _lock_group(session, current, base.version_group_id)
    doc = _new_document(
        current,
        storage,
        checked,
        title=title or base.title,
        visibility=visibility or base.visibility,
        doc_date=doc_date,
        version_group_id=base.version_group_id,
        version=max(d.version for d in group) + 1,
    )
    return await _store_and_queue(session, storage, queue, doc, checked.data)


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    current: StaffDep,
    session: SessionDep,
    status_filter: Annotated[Status | None, Query(alias="status")] = None,
    version_group_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[DocumentOut]:
    """Every document of the workspace in every status, newest first."""
    query = select(Document).where(Document.workspace_id == current.workspace_id)
    if status_filter is not None:
        query = query.where(Document.status == status_filter)
    if version_group_id is not None:
        query = query.where(Document.version_group_id == version_group_id)
    rows = await session.execute(
        query.order_by(Document.created_at.desc(), Document.id).limit(limit).offset(offset)
    )
    return [_out(d) for d in rows.scalars()]


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: uuid.UUID, current: StaffDep, session: SessionDep):
    doc = await _get_doc(session, current, document_id)
    return _out(doc, await _chunk_count(session, doc))


@router.get("/{document_id}/chunks", response_model=list[ChunkOut])
async def list_chunks(
    document_id: uuid.UUID,
    current: StaffDep,
    session: SessionDep,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[ChunkOut]:
    """The chunks made from a document, so staff can check a draft before publishing (B6)."""
    doc = await _get_doc(session, current, document_id)
    rows = await session.execute(
        select(
            Chunk.chunk_index,
            Chunk.page,
            Chunk.section,
            Chunk.token_count,
            Chunk.content,
            Chunk.embed_text,
            Chunk.embedding.is_not(None).label("has_embedding"),
            Chunk.is_ocr,
        )
        .where(Chunk.document_id == doc.id, Chunk.workspace_id == current.workspace_id)
        .order_by(Chunk.chunk_index)
        .limit(limit)
        .offset(offset)
    )
    return [ChunkOut(**row._mapping) for row in rows]


@router.patch("/{document_id}", response_model=DocumentOut)
async def update_document(
    document_id: uuid.UUID,
    body: DocumentPatch,
    current: StaffDep,
    session: SessionDep,
    queue: QueueDep,
) -> DocumentOut:
    """Change visibility (any time, SPEC B3), or title and date (draft or failed only: they
    are part of every chunk's header, so a draft is processed again)."""
    fields = body.model_fields_set
    if "title" in fields and body.title is None:
        raise AppError(422, "validation_error", "title: can't be empty.")
    if "visibility" in fields and body.visibility is None:
        raise AppError(422, "validation_error", "visibility: must be 'everyone' or 'staff'.")
    doc = await _get_doc(session, current, document_id, lock=True)

    header_changed = ("title" in fields and body.title != doc.title) or (
        "doc_date" in fields and body.doc_date != doc.doc_date
    )
    if header_changed and doc.status not in ("draft", "failed"):
        raise AppError(
            409,
            "not_editable",
            f"The title and date of a {doc.status} document can't change. "
            "Upload a new version instead.",
        )
    if "title" in fields and body.title is not None:
        doc.title = body.title.strip()
    if "doc_date" in fields:
        doc.doc_date = body.doc_date
    if body.visibility is not None:
        doc.visibility = body.visibility
    requeue = header_changed and doc.status == "draft"
    if requeue:
        change_status(doc, "processing")
    await session.commit()
    if requeue:
        await _queue(session, queue, doc)
    await session.refresh(doc)
    return _out(doc)


@router.post(
    "/{document_id}/reprocess", status_code=status.HTTP_202_ACCEPTED, response_model=DocumentOut
)
async def reprocess_document(
    document_id: uuid.UUID, current: StaffDep, session: SessionDep, queue: QueueDep
) -> DocumentOut:
    """Run ingestion again: after a failure, or for a document stuck in processing.
    Safe to repeat: ingestion is idempotent (SPEC C1)."""
    doc = await _get_doc(session, current, document_id, lock=True)
    if doc.status != "processing":  # already processing: just queue it again
        change_status(doc, "processing")
        doc.failure_reason = None
    await session.commit()
    await _queue(session, queue, doc)
    await session.refresh(doc)
    return _out(doc)


@router.post("/{document_id}/confirm-personal-data", response_model=DocumentOut)
async def confirm_personal_data(
    document_id: uuid.UUID, current: StaffDep, session: SessionDep
) -> DocumentOut:
    """A staff member confirms the personal data found in a draft may be published (SPEC B7)."""
    doc = await _get_doc(session, current, document_id, lock=True)
    if doc.status != "draft":
        raise AppError(409, "not_a_draft", "Only a draft can be confirmed.")
    if not doc.pii_findings:
        raise AppError(409, "no_personal_data", "No personal data was found in this document.")
    if doc.pii_confirmed_at is None:
        doc.pii_confirmed_at = utcnow()
        doc.pii_confirmed_by = current.user.id
        await session.commit()
    await session.refresh(doc)
    return _out(doc)


@router.post("/{document_id}/publish", response_model=DocumentOut)
async def publish_document(
    document_id: uuid.UUID, current: StaffDep, session: SessionDep
) -> DocumentOut:
    """Publish a draft (SPEC B4, B5, B7). If another version of the same document is
    published, it becomes "replaced" and its verified answers "needs_review", in the same
    transaction, while every version of the document is locked."""
    base = await _get_doc(session, current, document_id)
    group = await _lock_group(session, current, base.version_group_id)
    doc = next((d for d in group if d.id == document_id), None)
    if doc is None:  # deleted while we waited for the lock
        raise AppError(404, "not_found", NOT_FOUND)
    if doc.status != "draft":
        raise InvalidStatusChange(doc.status, "published")
    if doc.doc_date is None:
        raise AppError(409, "doc_date_required", "Set the document date before publishing.")
    if doc.pii_findings and doc.pii_confirmed_at is None:
        raise AppError(
            409,
            "personal_data_not_confirmed",
            "This document seems to contain personal data. Check it and confirm before publishing.",
        )
    old = next((d for d in group if d.status == "published"), None)
    if old is not None and old.version > doc.version:
        raise AppError(
            409, "newer_version_published", "A newer version of this document is already published."
        )

    if old is not None:
        change_status(old, "replaced")
        await session.flush()  # free the group's one "published" slot before taking it
        needs_review = await _mark_linked_answers(
            session,
            current,
            old,
            f'Source "{old.title}" (version {old.version}) was replaced by version {doc.version}.',
        )
        audit.record(
            session,
            workspace_id=current.workspace_id,
            actor_user_id=current.user.id,
            action="replace",
            target_type="document",
            target_id=old.id,
            details={
                "title": old.title,
                "version": old.version,
                "replaced_by": str(doc.id),
                "new_version": doc.version,
                "verified_answers_needing_review": needs_review,
            },
        )
    change_status(doc, "published")
    doc.published_at = utcnow()
    doc.published_by = current.user.id
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="publish",
        target_type="document",
        target_id=doc.id,
        details={
            "title": doc.title,
            "version": doc.version,
            "replaces": str(old.id) if old else None,
        },
    )
    await session.commit()
    await session.refresh(doc)
    return _out(doc)


@router.post("/{document_id}/unpublish", response_model=DocumentOut)
async def unpublish_document(
    document_id: uuid.UUID, current: StaffDep, session: SessionDep
) -> DocumentOut:
    """Take a published document out of search. Its verified answers need review."""
    doc = await _get_doc(session, current, document_id, lock=True)
    change_status(doc, "unpublished")
    needs_review = await _mark_linked_answers(
        session, current, doc, f'Source "{doc.title}" was unpublished.'
    )
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="unpublish",
        target_type="document",
        target_id=doc.id,
        details={
            "title": doc.title,
            "version": doc.version,
            "verified_answers_needing_review": needs_review,
        },
    )
    await session.commit()
    await session.refresh(doc)
    return _out(doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID, current: StaffDep, session: SessionDep, storage: StorageDep
) -> Response:
    """Delete a document, its chunks and its file. Its verified answers need review."""
    doc = await _get_doc(session, current, document_id, lock=True)
    needs_review = await _mark_linked_answers(
        session, current, doc, f'Source "{doc.title}" was deleted.'
    )
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="delete",
        target_type="document",
        target_id=doc.id,
        details={
            "title": doc.title,
            "version": doc.version,
            "status": doc.status,
            "verified_answers_needing_review": needs_review,
        },
    )
    key = doc.storage_key
    await session.delete(doc)
    await session.commit()
    try:
        await asyncio.to_thread(storage.delete, key)
    except OSError:
        log.exception("file_delete_failed", document_id=str(document_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
