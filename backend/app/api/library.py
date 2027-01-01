"""The library (D84): browse and read the published documents without asking a question.

- GET /library: search, category, department; newest first or most used first.
- GET /library/{id}: one document, its pages, and what later changed a part of it.
- GET /library/{id}/parts/{part}: the text of one page (Word files: of one part).

Members and guests get only what the one permission filter lets them read; anything else is
404, like a document that does not exist.
"""

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import CurrentUser, RedisDep, SessionDep, require_roles
from app.core import ratelimit
from app.core.errors import AppError
from app.core.security import utcnow
from app.models import Document
from app.services.authentication.permissions import Viewer, document_filter
from app.services.documents import library, profiles
from app.services.documents.categories import CATEGORIES

router = APIRouter(prefix="/library", tags=["library"])

ReaderDep = Annotated[
    CurrentUser, Depends(require_roles("member", "staff", "admin", allow_guests=True))
]
READS_PER_MINUTE = 120
NOT_FOUND = "Document not found."


class LibraryItem(BaseModel):
    id: uuid.UUID
    title: str
    doc_date: dt.date | None
    category: str
    category_label: str
    department: str | None
    page_count: int | None
    version: int
    staff_only: bool
    applies_to: dict[str, list]


class CategoryCount(BaseModel):
    value: str
    label: str
    count: int


class LibraryOut(BaseModel):
    total: int
    items: list[LibraryItem]
    categories: list[CategoryCount]
    departments: list[str]


class ChangedBy(BaseModel):
    document_id: uuid.UUID
    title: str
    doc_date: dt.date | None


class LibraryDocument(LibraryItem):
    parts: list[int]  # page numbers with text, or 1, 2, 3… for a file without pages
    has_pages: bool
    changed_by: ChangedBy | None = None
    changes: ChangedBy | None = None  # the document this one changes a part of


class PartOut(BaseModel):
    document_id: uuid.UUID
    part: int
    is_ocr: bool
    content: str


def _item(doc: Document) -> dict:
    return {
        "id": doc.id,
        "title": doc.title,
        "doc_date": doc.doc_date,
        "category": doc.category,
        "category_label": CATEGORIES.get(doc.category, CATEGORIES["other"]),
        "department": doc.department,
        "page_count": doc.page_count,
        "version": doc.version,
        "staff_only": doc.visibility == "staff",
        "applies_to": profiles.applies_of(doc.applies_to).as_dict(),
    }


@router.get("", response_model=LibraryOut)
async def browse_library(
    current: ReaderDep,
    session: SessionDep,
    redis: RedisDep,
    q: Annotated[str, Query(max_length=100, description="Words of the title or department")] = "",
    category: Annotated[str | None, Query(max_length=20)] = None,
    department: Annotated[str | None, Query(max_length=80)] = None,
    sort: Literal["newest", "popular"] = "newest",
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LibraryOut:
    """The documents this person may read. "popular" = used most as a source of answers in
    the last 90 days (only documents that were used)."""
    await ratelimit.hit(redis, "library", str(current.user.id), READS_PER_MINUTE, 60)
    viewer = Viewer.of(current)
    total, docs = await library.browse(
        session,
        viewer,
        now=utcnow(),
        search=q,
        category=category,
        department=department,
        popular=sort == "popular",
        limit=limit,
        offset=offset,
    )
    counts, departments = await library.facets(session, viewer)
    return LibraryOut(
        total=total,
        items=[LibraryItem(**_item(d)) for d in docs],
        categories=[
            CategoryCount(value=key, label=label, count=counts[key])
            for key, label in CATEGORIES.items()
            if counts.get(key)
        ],
        departments=departments,
    )


@router.get("/{document_id}", response_model=LibraryDocument)
async def library_document(
    document_id: uuid.UUID, current: ReaderDep, session: SessionDep
) -> LibraryDocument:
    viewer = Viewer.of(current)
    doc = await session.scalar(
        select(Document).where(Document.id == document_id, document_filter(viewer))
    )
    if doc is None:
        raise AppError(404, "not_found", NOT_FOUND)
    changed = (await library.changed_by(session, viewer, [doc.id])).get(doc.id)
    amends = None
    if doc.amends_id:
        amends = await session.scalar(
            select(Document).where(Document.id == doc.amends_id, document_filter(viewer))
        )
    return LibraryDocument(
        **_item(doc),
        parts=await library.parts_of(session, viewer, doc.id),
        has_pages=doc.page_count is not None,
        changed_by=ChangedBy(**changed) if changed else None,
        changes=ChangedBy(document_id=amends.id, title=amends.title, doc_date=amends.doc_date)
        if amends
        else None,
    )


@router.get("/{document_id}/parts/{part}", response_model=PartOut)
async def library_part(
    document_id: uuid.UUID,
    part: Annotated[int, Path(ge=1, le=100_000)],
    current: ReaderDep,
    session: SessionDep,
    redis: RedisDep,
) -> PartOut:
    await ratelimit.hit(redis, "library", str(current.user.id), READS_PER_MINUTE, 60)
    found = await library.part_text(session, Viewer.of(current), document_id, part)
    if found is None:
        raise AppError(404, "not_found", NOT_FOUND)
    return PartOut(document_id=document_id, part=part, content=found[0], is_ocr=found[1])
