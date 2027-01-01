"""Source viewer (SPEC K1, D1): the text behind one [S#] citation.

A citation in an answer names a chunk. Tapping it in the web app opens this: title, date,
page or section, and the chunk text. The chunk is read through the one permission filter
(`visible_chunks`), so a member or guest can never open a draft, a staff-only document, a
replaced version or another workspace's chunk: all of those are 404, like a missing id.
"""

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import CurrentUser, RedisDep, SessionDep, SettingsDep, require_roles
from app.core import ratelimit
from app.core.errors import AppError
from app.models import Chunk, Document
from app.services.authentication.permissions import Viewer, visible_chunks

router = APIRouter(tags=["ask"])

ReaderDep = Annotated[
    CurrentUser, Depends(require_roles("member", "staff", "admin", allow_guests=True))
]
SOURCE_NOT_FOUND = "Source not found."
SOURCES_PER_MINUTE = 60


class SourceOut(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    doc_date: dt.date | None
    status: str  # "published", or "draft" in a staff preview (SPEC B6)
    page: int | None
    section: str | None
    is_ocr: bool  # read by OCR from a scanned page: may contain small errors (SPEC C6)
    content: str


@router.get("/sources/{chunk_id}", response_model=SourceOut)
async def get_source(
    chunk_id: uuid.UUID,
    current: ReaderDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
    preview_drafts: bool = False,
) -> SourceOut:
    """One cited chunk, if this user may read it (the same filter as search and answers)."""
    await ratelimit.hit(redis, "source", str(current.user.id), SOURCES_PER_MINUTE, 60)
    query = (
        visible_chunks(Viewer.of(current), preview_drafts=preview_drafts)
        .add_columns(Document.title, Document.doc_date, Document.status)
        .where(Chunk.id == chunk_id)
    )
    row = (await session.execute(query)).one_or_none()
    if row is None:
        raise AppError(404, "not_found", SOURCE_NOT_FOUND)
    chunk, title, doc_date, doc_status = row
    return SourceOut(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        title=title,
        doc_date=doc_date,
        status=doc_status,
        page=chunk.page,
        section=chunk.section,
        is_ocr=chunk.is_ocr,
        content=chunk.content,
    )


class PageOut(BaseModel):
    """9D ST6: the whole page a citation came from (every visible chunk of that page)."""

    document_id: uuid.UUID
    title: str
    doc_date: dt.date | None
    page: int
    content: str


@router.get("/sources/{chunk_id}/page", response_model=PageOut)
async def get_source_page(
    chunk_id: uuid.UUID,
    current: ReaderDep,
    session: SessionDep,
    settings: SettingsDep,
    redis: RedisDep,
    preview_drafts: bool = False,
) -> PageOut:
    """The page around a cited chunk, read through the one permission filter: a chunk this
    user may not see, or one without a page (Word files), is 404."""
    await ratelimit.hit(redis, "source", str(current.user.id), SOURCES_PER_MINUTE, 60)
    viewer = Viewer.of(current)
    row = (
        await session.execute(
            visible_chunks(viewer, preview_drafts=preview_drafts)
            .add_columns(Document.title, Document.doc_date)
            .where(Chunk.id == chunk_id)
        )
    ).one_or_none()
    if row is None or row[0].page is None:
        raise AppError(404, "not_found", SOURCE_NOT_FOUND)
    chunk, title, doc_date = row
    parts = (
        await session.scalars(
            visible_chunks(viewer, preview_drafts=preview_drafts)
            .where(Chunk.document_id == chunk.document_id, Chunk.page == chunk.page)
            .order_by(Chunk.chunk_index)
        )
    ).all()
    # table-row chunks repeat text from their table chunk: keep each text once, in order
    seen: set[str] = set()
    texts = [p.content for p in parts if not (p.content in seen or seen.add(p.content))]
    return PageOut(
        document_id=chunk.document_id,
        title=title,
        doc_date=doc_date,
        page=chunk.page,
        content="\n\n".join(texts),
    )


class WhatsNewOut(BaseModel):
    title: str
    doc_date: dt.date | None
    kind: str  # Circular, Notification, ... (from the title)
    document_id: uuid.UUID  # D84: opens it in the library


@router.get("/whats-new", response_model=list[WhatsNewOut])
async def whats_new(current: ReaderDep, session: SessionDep) -> list[WhatsNewOut]:
    """9D: the newest documents this user can see (the D13 catalog, through the one
    permission filter), for the chat's "What's new" list."""
    from app.core.config import get_settings
    from app.services.rag.generation.prompts import workspace_today
    from app.services.rag.retrieval.catalog import build_catalog

    entries = await build_catalog(
        session, Viewer.of(current), "", workspace_today(current.workspace, get_settings())
    )
    return [
        WhatsNewOut(title=e.title, doc_date=e.doc_date, kind=e.kind, document_id=e.document_id)
        for e in entries[:5]
    ]
