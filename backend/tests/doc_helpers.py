"""Helpers for document tests: fixture files, uploads and running ingestion inline."""

import uuid

from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Chunk, Document
from app.providers.fakes import FakeEmbedder
from app.services.documents.storage import Storage
from app.services.rag.ingestion.ingest import ingest_document
from tests.auth_helpers import csrf
from tests.fixture_builder import fixtures_dir

PDF_MIME = "application/pdf"


def fixture_bytes(name: str) -> bytes:
    return (fixtures_dir() / name).read_bytes()


async def upload(
    client: AsyncClient,
    *,
    name: str = "exam_rules_v1.pdf",
    data: bytes | None = None,
    path: str = "/documents",
    mime: str = PDF_MIME,
    **form: str,
) -> Response:
    content = fixture_bytes(name) if data is None else data
    return await client.post(
        path, files={"file": (name, content, mime)}, data=form, headers=csrf(client)
    )


async def ingest(
    session: AsyncSession,
    storage: Storage,
    settings: Settings,
    document_id: uuid.UUID | str,
    embedder=None,
) -> str:
    return await ingest_document(
        session,
        document_id=uuid.UUID(str(document_id)),
        storage=storage,
        embedder=embedder or FakeEmbedder(dim=settings.EMBED_DIM),
        settings=settings,
    )


async def get_doc(session: AsyncSession, document_id) -> Document | None:
    return await session.get(Document, uuid.UUID(str(document_id)), populate_existing=True)


async def chunks_of(session: AsyncSession, document_id) -> list[Chunk]:
    rows = await session.execute(
        select(Chunk)
        .where(Chunk.document_id == uuid.UUID(str(document_id)))
        .order_by(Chunk.chunk_index)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())
