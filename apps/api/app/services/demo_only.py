"""9E E5: the public deploy hosts only the demo workspace (fictional documents).

The owner's pilot data (real college circulars) must never go online by accident: in
production the API refuses to start while a non-demo workspace exists, unless
ALLOW_PRIVATE_WORKSPACES=true says it is meant to. Documents marked as synthetic test
documents (the owner's generator of college-style test documents writes "SYNTHETIC TEST
DOCUMENT" on them) can't be published in production, and staff see a warning in development.
"""

import uuid

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Chunk, Document, Workspace

SYNTHETIC_MARK = "SYNTHETIC TEST DOCUMENT"


class PrivateWorkspacesInProduction(RuntimeError):
    pass


async def ensure_demo_only(session: AsyncSession, settings: Settings) -> None:
    if settings.ENV != "production" or settings.ALLOW_PRIVATE_WORKSPACES:
        return
    private = (
        await session.scalars(select(Workspace.slug).where(Workspace.is_demo.is_(False)))
    ).all()
    if private:
        raise PrivateWorkspacesInProduction(
            "This server is for the public demo only, but it has private workspaces: "
            + ", ".join(sorted(private))
            + ". Remove them, or set ALLOW_PRIVATE_WORKSPACES=true if that is intended."
        )


async def is_synthetic_test(session: AsyncSession, document_id: uuid.UUID) -> bool:
    pattern = f"%{SYNTHETIC_MARK}%"
    title_hit = select(Document.id).where(Document.id == document_id, Document.title.ilike(pattern))
    chunk_hit = select(Chunk.id).where(
        Chunk.document_id == document_id,
        or_(Chunk.content.ilike(pattern), Chunk.section.ilike(pattern)),
    )
    return bool(
        await session.scalar(select(title_hit.exists()))
        or await session.scalar(select(chunk_hit.exists()))
    )
