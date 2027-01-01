"""Helpers for search and answer tests: documents with embedded chunks (FakeEmbedder)."""

import datetime as dt

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Chunk,
    Document,
    FeatureFlag,
    VerifiedAnswer,
    VerifiedAnswerSource,
    Workspace,
)
from app.providers.fakes import FakeEmbedder
from app.services.rag.chunking.chunking import build_header, count_tokens
from tests.factories import make_document

EMBEDDER = FakeEmbedder(dim=1024)
DAY = dt.date(2025, 7, 16)


async def add_chunk(
    session: AsyncSession,
    doc: Document,
    content: str,
    *,
    index: int | None = None,
    page: int | None = 1,
    section: str | None = None,
    is_ocr: bool = False,
    embed: bool = True,
) -> Chunk:
    header = build_header(doc.title, doc.doc_date, section)
    embed_text = f"{header}\n{content}"
    if index is None:
        index = getattr(doc, "_next_index", 0)
    doc._next_index = index + 1  # type: ignore[attr-defined]
    chunk = Chunk(
        workspace_id=doc.workspace_id,
        document_id=doc.id,
        chunk_index=index,
        content=content,
        embed_text=embed_text,
        page=page,
        section=section,
        token_count=count_tokens(content),
        is_ocr=is_ocr,
        embedding=EMBEDDER.vector(embed_text) if embed else None,
    )
    session.add(chunk)
    await session.flush()
    return chunk


async def make_doc_with_chunks(
    session: AsyncSession,
    workspace: Workspace,
    contents: list[str],
    *,
    title: str = "Exam rules",
    status: str = "published",
    visibility: str = "everyone",
    doc_date: dt.date | None = DAY,
    **chunk_kw,
) -> Document:
    doc = await make_document(
        session,
        workspace,
        title=title,
        status=status,
        visibility=visibility,
        doc_date=doc_date,
    )
    for i, content in enumerate(contents):
        await add_chunk(session, doc, content, index=i, page=i + 1, **chunk_kw)
    return doc


VERIFIED_Q = "When is the DBMS exam?"


async def add_verified(
    session,
    ws,
    question=VERIFIED_Q,
    answer="Verified: 12 November, hall B.",
    *,
    source: Document | bool | None = True,
    **kw,
):
    """An approved verified answer. source=True links a new published document (an answer
    needs at least one visible source to be served); pass a Document, or None for none."""
    va = VerifiedAnswer(
        workspace_id=ws.id,
        question=question,
        question_embedding=EMBEDDER.vector(question),
        answer=answer,
        status=kw.pop("status", "approved"),
        **kw,
    )
    session.add(va)
    await session.flush()
    if source is True:
        source = await make_document(
            session, ws, title="Exam timetable", status="published", doc_date=DAY
        )
    if isinstance(source, Document):
        session.add(
            VerifiedAnswerSource(
                workspace_id=ws.id, verified_answer_id=va.id, document_id=source.id
            )
        )
        await session.flush()
    return va


async def matching_off(session, ws) -> None:
    """Turn off verified answers before search (SPEC F3) in this workspace, so a test reaches
    the daily-cap (E5) or outage (E6) path that serves verified answers on its own."""
    session.add(FeatureFlag(workspace_id=ws.id, key="verified_matching", enabled=False))
    await session.flush()
