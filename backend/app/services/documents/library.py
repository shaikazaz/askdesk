"""The library (D84): the documents a person may read, to browse without asking.

Everything goes through the one permission filter (permissions.py), so a member or guest
never sees a draft, a staff-only document or a replaced version here either."""

import datetime as dt
import uuid
from collections.abc import Sequence

from sqlalchemy import ColumnElement, String, and_, cast, func, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, Document, Message
from app.services.authentication.permissions import Viewer, document_filter, visible_chunks

USED_DAYS = 90
# Word files have no pages: this many text pieces make one screen
PIECES_PER_PART = 8


def text_search(search: str) -> ColumnElement[bool]:
    """Every word must be in the title, the department or the file name."""
    out = []
    for word in search.split()[:8]:
        safe = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{safe}%"
        out.append(
            or_(
                Document.title.ilike(pattern, escape="\\"),
                Document.department.ilike(pattern, escape="\\"),
                Document.original_filename.ilike(pattern, escape="\\"),
            )
        )
    return and_(true(), *out)


def used_counts(workspace_id: uuid.UUID, since: dt.datetime):
    """Subquery (document_id, times): in how many answers each document was a source."""
    cited = (
        select(
            Message.id.label("message_id"),
            func.jsonb_array_elements(Message.citations, type_=JSONB)["document_id"].astext.label(
                "doc"
            ),
        )
        .where(
            Message.workspace_id == workspace_id,
            Message.role == "assistant",
            Message.origin.is_(None),
            Message.created_at >= since,
            func.jsonb_typeof(Message.citations) == "array",
        )
        .subquery()
    )
    return (
        select(cited.c.doc, func.count(func.distinct(cited.c.message_id)).label("times"))
        .where(cited.c.doc.is_not(None))
        .group_by(cited.c.doc)
        .subquery()
    )


async def browse(
    session: AsyncSession,
    viewer: Viewer,
    *,
    now: dt.datetime,
    search: str = "",
    category: str | None = None,
    department: str | None = None,
    popular: bool = False,
    limit: int = 30,
    offset: int = 0,
) -> tuple[int, Sequence[Document]]:
    query = select(Document).where(document_filter(viewer))
    if search.strip():
        query = query.where(text_search(search))
    if category:
        query = query.where(Document.category == category)
    if department:
        query = query.where(Document.department == department)
    if popular:  # only documents that were a source at least once
        used = used_counts(viewer.workspace_id, now - dt.timedelta(days=USED_DAYS))
        query = query.join(used, used.c.doc == cast(Document.id, String)).order_by(
            used.c.times.desc()
        )
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = await session.scalars(
        query.order_by(Document.doc_date.desc(), Document.title, Document.id)
        .limit(limit)
        .offset(offset)
    )
    return total or 0, rows.all()


async def facets(session: AsyncSession, viewer: Viewer) -> tuple[dict[str, int], list[str]]:
    """How many readable documents each category has, and the departments there are."""
    rows = await session.execute(
        select(Document.category, func.count())
        .where(document_filter(viewer))
        .group_by(Document.category)
    )
    departments = await session.scalars(
        select(Document.department)
        .where(document_filter(viewer), Document.department.is_not(None))
        .distinct()
        .order_by(Document.department)
    )
    return {k: n for k, n in rows.all()}, [d for d in departments if d]


async def changed_by(
    session: AsyncSession, viewer: Viewer, document_ids: Sequence[uuid.UUID], *, preview=False
) -> dict[uuid.UUID, dict]:
    """{document: the newest readable document that staff marked as changing a part of it}."""
    if not document_ids:
        return {}
    rows = await session.execute(
        select(Document.amends_id, Document.id, Document.title, Document.doc_date)
        .where(
            Document.amends_id.in_(document_ids),
            document_filter(viewer, preview_drafts=preview),
        )
        .order_by(Document.doc_date.asc().nulls_first())
    )
    return {
        amended: {
            "document_id": str(doc_id),
            "title": title,
            "doc_date": day.isoformat() if day else None,
        }
        for amended, doc_id, title, day in rows.all()  # the newest one is the last one written
    }


def joined_text(pieces: Sequence[Chunk]) -> str:
    """The pieces of one page as one text. Neighbouring pieces repeat their last sentences,
    and every table row is stored once more on its own: each text is shown once."""
    out = ""
    for piece in pieces:
        text = piece.content.strip()
        if not text or text in out:
            continue
        same = 0
        for size in range(min(len(text), len(out), 1200), 15, -1):
            if out.endswith(text[:size]):
                same = size
                break
        out = out + text[same:] if same else (out + "\n\n" + text if out else text)
    return out


async def parts_of(session: AsyncSession, viewer: Viewer, document_id: uuid.UUID) -> list[int]:
    """The page numbers with text; a file without pages (Word) has parts 1, 2, 3…"""
    base = visible_chunks(viewer).where(Chunk.document_id == document_id).subquery()
    pages = (
        await session.scalars(
            select(base.c.page).where(base.c.page.is_not(None)).distinct().order_by(base.c.page)
        )
    ).all()
    if pages:
        return [p for p in pages if p is not None]
    count = await session.scalar(select(func.count()).select_from(base)) or 0
    return list(range(1, -(-count // PIECES_PER_PART) + 1))


async def part_text(
    session: AsyncSession, viewer: Viewer, document_id: uuid.UUID, part: int
) -> tuple[str, bool] | None:
    """(text, read by OCR) of one page or part; None if there is none this viewer may read."""
    query = visible_chunks(viewer).where(Chunk.document_id == document_id)
    rows = (
        await session.scalars(query.where(Chunk.page == part).order_by(Chunk.chunk_index))
    ).all()
    if not rows:
        rows = (
            await session.scalars(
                query.where(Chunk.page.is_(None))
                .order_by(Chunk.chunk_index)
                .limit(PIECES_PER_PART)
                .offset((part - 1) * PIECES_PER_PART)
            )
        ).all()
    if not rows:
        return None
    return joined_text(rows), any(r.is_ocr for r in rows)
