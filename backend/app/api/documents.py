"""Staff document management (SPEC B1-B7). Staff and admins only; members and guests get 403.

Every query is filtered by the caller's workspace: a document of another workspace gets
the same 404 as one that does not exist (SPEC A1).

Lifecycle: upload -> processing -> (Celery) -> draft -> publish. A revised file is uploaded
as a new version of the same group; publishing it replaces the old version (SPEC B5).

These endpoints manage documents in every status, so they don't use the permission filter
(services/authentication/permissions.py): that filter is for search and answers, where members
read.
"""

import asyncio
import datetime as dt
import json
import uuid
from collections.abc import Sequence
from typing import Annotated, Any, Literal, get_args

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, ReauthDep, SessionDep, SettingsDep, require_roles
from app.core.config import Settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import Chunk, Document, User
from app.services import audit
from app.services.demo_only import is_synthetic_test
from app.services.documents import profiles, publishing
from app.services.documents.categories import CATEGORIES, guess_category
from app.services.documents.document_states import change_status, new_job_token
from app.services.documents.files import CheckedFile, FileRejected, check_upload
from app.services.documents.library import text_search
from app.services.documents.storage import Storage, get_storage
from app.services.rag.ingestion.ingest_queue import IngestQueue, get_ingest_queue
from app.services.rag.query.vocabulary import refresh_vocabulary

router = APIRouter(prefix="/documents", tags=["documents"])
log = get_logger("app.api.documents")

StaffDep = Annotated[CurrentUser, Depends(require_roles("staff", "admin"))]
AdminOnlyDep = Annotated[CurrentUser, Depends(require_roles("admin"))]
QueueDep = Annotated[IngestQueue, Depends(get_ingest_queue)]
StorageDep = Annotated[Storage, Depends(get_storage)]
Visibility = Literal["everyone", "staff"]
Category = Literal[
    "exams", "calendar", "holidays", "attendance", "fees", "admissions", "events", "hostel",
    "placements", "policy", "other",
]  # fmt: skip
assert set(CATEGORIES) == set(get_args(Category))  # noqa: S101  # one list
Status = Literal["processing", "draft", "failed", "published", "replaced", "unpublished"]

NOT_FOUND = "Document not found."
QUEUE_DOWN_REASON = "Could not start processing (the job queue is down). Press Reprocess."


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
    extraction: dict[str, Any] | None = Field(
        default=None,
        description="D106: how well the pages were read: counts per status, and the pages to check",
    )
    created_at: dt.datetime
    published_at: dt.datetime | None
    chunk_count: int | None = None
    # 9E E5: the text says "SYNTHETIC TEST DOCUMENT" (the owner's generated test circulars):
    # never published in production; staff see a warning in development. Detail only.
    synthetic_test: bool | None = None
    # 9E E1: who it is for; empty lists = everyone (search ranks with it, never hides)
    applies_to: dict[str, list] = Field(
        default_factory=lambda: {"programmes": [], "years": [], "levels": []}
    )
    category: str = "other"  # D84
    department: str | None = None
    amends_id: uuid.UUID | None = Field(
        default=None, description="D84: this document changes a part of that one"
    )
    amends_title: str | None = None  # detail only
    uploaded_by: str | None = Field(default=None, description="Email of the uploader (staff view)")
    published_by: str | None = None


class DocumentPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    visibility: Visibility | None = None
    doc_date: dt.date | None = None
    applies_to: dict[str, Any] | None = Field(
        default=None,
        description='9E E1: {"programmes": ["ECE"], "years": [2], "levels": []}; empty = everyone',
    )
    category: Category | None = None
    department: str | None = Field(default=None, max_length=80)
    amends_id: uuid.UUID | None = None


class ChunkOut(BaseModel):
    chunk_index: int
    page: int | None
    section: str | None
    token_count: int
    content: str
    embed_text: str
    has_embedding: bool
    is_ocr: bool  # read by OCR from a scanned page (SPEC C6)


def _out(
    doc: Document,
    chunk_count: int | None = None,
    synthetic_test: bool | None = None,
    *,
    amends_title: str | None = None,
    emails: dict[uuid.UUID, str] | None = None,
) -> DocumentOut:
    emails = emails or {}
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
        extraction=doc.extraction,
        created_at=doc.created_at,
        published_at=doc.published_at,
        chunk_count=chunk_count,
        synthetic_test=synthetic_test,
        applies_to=profiles.applies_of(doc.applies_to).as_dict(),
        category=doc.category,
        department=doc.department,
        amends_id=doc.amends_id,
        amends_title=amends_title,
        uploaded_by=emails.get(doc.uploaded_by) if doc.uploaded_by else None,
        published_by=emails.get(doc.published_by) if doc.published_by else None,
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
    return await publishing.lock_group(session, current.workspace_id, version_group_id)


async def _chunk_count(session: AsyncSession, doc: Document) -> int:
    count = await session.scalar(
        select(func.count()).select_from(Chunk).where(Chunk.document_id == doc.id)
    )
    return count or 0


async def _emails(session: AsyncSession, docs: Sequence[Document]) -> dict[uuid.UUID, str]:
    """Who uploaded and published (D84): staff of the same workspace, shown to staff only."""
    ids = {u for d in docs for u in (d.uploaded_by, d.published_by) if u}
    if not ids:
        return {}
    rows = await session.execute(select(User.id, User.email).where(User.id.in_(ids)))
    return {k: v for k, v in rows.all() if v}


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


def _applies_to(current: CurrentUser, raw: str | dict | None) -> dict | None:
    """9E E1: checks "applies to" against the college's lists (a form sends JSON text)."""
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise AppError(422, "validation_error", "applies_to: must be JSON.") from None
    try:
        return profiles.check_applies(
            raw,  # type: ignore[arg-type]
            profiles.options_of(current.workspace.settings),
        ).as_dict()
    except ValueError as exc:
        raise AppError(422, "validation_error", str(exc)) from None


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
    applies_to: dict | None = None,
    category: str | None = None,
    department: str | None = None,
) -> Document:
    default_title = checked.filename.rsplit(".", 1)[0].replace("_", " ").strip()
    title = ((title or "").strip() or default_title or "Untitled")[:300]
    return Document(
        id=uuid.uuid4(),
        workspace_id=current.workspace_id,
        version_group_id=version_group_id,
        version=version,
        title=title,
        category=category or guess_category(title),
        department=department,
        original_filename=checked.filename,
        storage_key=storage.new_key(),
        mime_type=checked.mime_type,
        size_bytes=len(checked.data),
        sha256=checked.sha256,
        applies_to=applies_to or {},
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
    except IntegrityError as exc:
        await session.rollback()
        await asyncio.to_thread(storage.delete, doc.storage_key)
        # 9C2 DO10: say which race it was (two versions at once, or the same file twice)
        if "version" in str(exc.orig):
            raise AppError(
                409,
                "version_conflict",
                "Another new version of this document was uploaded at the same moment. "
                "Reload the page and try again.",
            ) from None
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
    return await publishing.mark_linked_answers(session, current.workspace_id, doc, reason)


async def _amended(
    session: AsyncSession, current: CurrentUser, doc: Document, amends_id: uuid.UUID | None
) -> uuid.UUID | None:
    """D84: "changes a part of": another document of this workspace, never itself, another
    version of itself, or a document that already changes this one."""
    if amends_id is None:
        return None
    other = await _get_doc(session, current, amends_id)
    if other.version_group_id == doc.version_group_id:
        raise AppError(
            409, "same_document", "That is the same document. Upload a new version instead."
        )
    if other.amends_id == doc.id:
        raise AppError(409, "circular_change", "That document already changes this one.")
    return other.id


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
    applies_to: Annotated[
        str | None, Form(max_length=2000, description='9E E1: JSON, e.g. {"programmes": ["ECE"]}')
    ] = None,
) -> DocumentOut:
    """Upload a new document (SPEC B1). It is processed in the background, then becomes a
    draft (or failed, with a reason)."""
    applies = _applies_to(current, applies_to)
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
        applies_to=applies,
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
    applies_to: Annotated[
        str | None, Form(max_length=2000, description="9E E1: JSON; default: the live version's")
    ] = None,
) -> DocumentOut:
    """Upload a revised file as the next version of a document (SPEC B5). The published
    version stays live until the new one is published. Title, visibility and "applies to"
    default to the published version's (else the newest version's)."""
    applies = _applies_to(current, applies_to)
    base = await _get_doc(session, current, document_id)
    checked = await _read_upload(file, settings)
    await _refuse_duplicate(session, current, checked.sha256)
    group = await _lock_group(session, current, base.version_group_id)
    # 9C2 DO4: the defaults come from the live (published) version, else the newest one, not
    # from whichever version was clicked: a staff-only v2 must not be followed by an
    # "everyone" v3 copied from v1.
    model = next((d for d in group if d.status == "published"), None) or max(
        group, key=lambda d: d.version
    )
    doc = _new_document(
        current,
        storage,
        checked,
        title=title or model.title,
        visibility=visibility or model.visibility,
        doc_date=doc_date,
        version_group_id=base.version_group_id,
        version=max(d.version for d in group) + 1,
        applies_to=applies if applies is not None else model.applies_to,
        category=model.category,
        department=model.department,
    )
    return await _store_and_queue(session, storage, queue, doc, checked.data)


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    current: StaffDep,
    session: SessionDep,
    status_filter: Annotated[Status | None, Query(alias="status")] = None,
    version_group_id: uuid.UUID | None = None,
    q: Annotated[str, Query(max_length=100, description="Words of title, file or department")] = "",
    category: Category | None = None,
    department: Annotated[str | None, Query(max_length=80)] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[DocumentOut]:
    """Every document of the workspace in every status, newest first."""
    query = select(Document).where(Document.workspace_id == current.workspace_id)
    if status_filter is not None:
        query = query.where(Document.status == status_filter)
    if version_group_id is not None:
        query = query.where(Document.version_group_id == version_group_id)
    if q.strip():
        query = query.where(text_search(q))
    if category is not None:
        query = query.where(Document.category == category)
    if department:
        query = query.where(Document.department == department)
    rows = await session.execute(
        query.order_by(Document.created_at.desc(), Document.id).limit(limit).offset(offset)
    )
    docs = rows.scalars().all()
    emails = await _emails(session, docs)
    return [_out(d, emails=emails) for d in docs]


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: uuid.UUID, current: StaffDep, session: SessionDep):
    doc = await _get_doc(session, current, document_id)
    amends_title = None
    if doc.amends_id:
        amends_title = await session.scalar(
            select(Document.title).where(
                Document.id == doc.amends_id, Document.workspace_id == current.workspace_id
            )
        )
    return _out(
        doc,
        await _chunk_count(session, doc),
        await is_synthetic_test(session, doc.id),
        amends_title=amends_title,
        emails=await _emails(session, [doc]),
    )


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
    visibility_changed = body.visibility is not None and body.visibility != doc.visibility
    if body.visibility is not None:
        doc.visibility = body.visibility
    if "applies_to" in fields:  # 9E E1: ranking only, any status, no reprocessing
        doc.applies_to = _applies_to(current, body.applies_to or {}) or {}
    if body.category is not None:  # D84: for browsing; any status, no reprocessing
        doc.category = body.category
    if "department" in fields:
        doc.department = " ".join((body.department or "").split()) or None
    if "amends_id" in fields:
        before = doc.amends_id
        doc.amends_id = await _amended(session, current, doc, body.amends_id)
        if doc.amends_id != before:
            audit.record(
                session,
                workspace_id=current.workspace_id,
                actor_user_id=current.user.id,
                action="amends_changed",
                target_type="document",
                target_id=doc.id,
                details={"title": doc.title, "changes": str(doc.amends_id or "")},
            )
    if visibility_changed and doc.status == "published":
        await session.flush()
        await refresh_vocabulary(session, current.workspace_id)  # SPEC D7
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


@router.post(
    "/{document_id}/reprocess-published",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DocumentOut,
)
async def reprocess_published_document(
    document_id: uuid.UUID, current: AdminOnlyDep, session: SessionDep, queue: QueueDep
) -> DocumentOut:
    """Admins: process a PUBLISHED document again with the current rules (e.g. table rows
    as their own chunks, SPEC D9). It stays published and searchable; its new chunks
    replace the old ones in one transaction when they are ready. Audited."""
    doc = await _get_doc(session, current, document_id, lock=True)
    if doc.status != "published":
        raise AppError(409, "not_published", "Only published documents are reprocessed in place.")
    new_job_token(doc)  # 9C2 DO9: an earlier reprocess still running won't swap its chunks
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="reprocess_published",
        target_type="document",
        target_id=doc.id,
        details={"title": doc.title, "version": doc.version},
    )
    await session.commit()
    try:
        await queue.enqueue_reprocess_published(doc.id)
    except Exception as exc:
        log.exception("reprocess_queue_failed", document_id=str(doc.id))
        raise AppError(
            503, "queue_unavailable", "The background worker can't be reached. Try again later."
        ) from exc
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
    document_id: uuid.UUID, current: StaffDep, session: SessionDep, settings: SettingsDep
) -> DocumentOut:
    """Publish a draft (SPEC B4, B5, B7). If another version of the same document is
    published, it becomes "replaced" and its verified answers "needs_review", in the same
    transaction, while every version of the document is locked."""
    base = await _get_doc(session, current, document_id)
    doc = await publishing.publish(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        document_id=document_id,
        version_group_id=base.version_group_id,
        stale_similarity=settings.VERIFIED_STALE_MIN_SIMILARITY,
        refuse_synthetic=settings.ENV == "production",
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
    await session.flush()
    await refresh_vocabulary(session, current.workspace_id)  # SPEC D7
    await session.commit()
    await session.refresh(doc)
    return _out(doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID,
    current: StaffDep,
    _fresh: ReauthDep,
    session: SessionDep,
    storage: StorageDep,
) -> Response:
    """Delete a document, its chunks and its file (re-auth, SPEC A14). Its verified answers
    need review."""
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
    was_published = doc.status == "published"
    await session.delete(doc)
    if was_published:
        await session.flush()
        await refresh_vocabulary(session, current.workspace_id)  # SPEC D7
    await session.commit()
    try:
        await asyncio.to_thread(storage.delete, key)
    except OSError:
        log.exception("file_delete_failed", document_id=str(document_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
