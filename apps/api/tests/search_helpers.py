"""Helpers for search and answer tests: documents with embedded chunks (FakeEmbedder)."""

import datetime as dt

from sqlalchemy.ext.asyncio import AsyncSession

from app.ingest.chunking import build_header, count_tokens
from app.models import Chunk, Document, VerifiedAnswer, Workspace
from app.providers.fakes import FakeEmbedder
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
    session, ws, question=VERIFIED_Q, answer="Verified: 12 November, hall B.", **kw
):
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
    return va
