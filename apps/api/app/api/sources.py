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
from app.services.permissions import Viewer, visible_chunks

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
