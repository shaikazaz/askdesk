"""The public demo on one small free server (docs/RUNBOOK.md, "Free hosting").

    python -m app.demo_server

One process: database migrations, the demo workspace and its fictional documents (only what
is missing), the document files, then the API. The server's disk is emptied at every restart,
so the original files are written again from the image; their rows stay in PostgreSQL.
"""

import asyncio
import hashlib
import os
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.seed_demo import DEFAULT_DIR, Manifest, load_manifest, run_seed_demo
from app.services.documents.storage import Storage


def set_public_address() -> None:
    """Render tells the server its own https address; use it unless APP_BASE_URL is set."""
    if not os.environ.get("APP_BASE_URL") and os.environ.get("RENDER_EXTERNAL_URL"):
        os.environ["APP_BASE_URL"] = os.environ["RENDER_EXTERNAL_URL"]


async def is_complete(
    session: AsyncSession, slug: str, manifest: Manifest, hashes: set[str]
) -> bool:
    """Every demo document is live (or replaced) and every Try-these answer is there. Only
    compares hashes, so waking up does not read the PDFs again."""
    from app.models import Document, VerifiedAnswer, Workspace

    workspace_id = await session.scalar(
        select(Workspace.id).where(Workspace.slug == slug, Workspace.is_demo)
    )
    if workspace_id is None:
        return False
    found = await session.scalars(
        select(Document.sha256).where(
            Document.workspace_id == workspace_id,
            Document.status.in_(("published", "replaced")),
        )
    )
    answers = await session.scalar(
        select(func.count(func.distinct(VerifiedAnswer.question))).where(
            VerifiedAnswer.workspace_id == workspace_id,
            VerifiedAnswer.status == "approved",
            VerifiedAnswer.question.in_([t.question for t in manifest.try_these]),
        )
    )
    return hashes <= set(found) and answers == len(manifest.try_these)


async def restore_files(
    session: AsyncSession, storage: Storage, files: dict[str, bytes], slug: str
) -> int:
    """Write the original files the disk lost. Returns how many were written."""
    from app.models import Document, Workspace

    rows = await session.execute(
        select(Document.storage_key, Document.sha256)
        .join(Workspace, Workspace.id == Document.workspace_id)
        .where(Workspace.slug == slug, Workspace.is_demo)
    )
    written = 0
    for key, sha256 in rows:
        if sha256 in files and not storage.exists(key):
            storage.save(key, files[sha256])
            written += 1
    return written


async def prepare() -> None:
    from app.core.config import get_settings
    from app.database.session import make_engine, make_sessionmaker
    from app.providers.factory import get_embedder
    from app.seed import SeedInput, run_seed
    from app.services.documents.storage import DiskStorage

    settings = get_settings()
    slug = settings.DEMO_WORKSPACE_SLUG
    folder = Path(os.environ.get("DEMO_DOCS_DIR", DEFAULT_DIR))
    manifest = load_manifest(folder)
    contents = [(folder / d.file).read_bytes() for d in manifest.documents]
    files = {hashlib.sha256(data).hexdigest(): data for data in contents}
    storage = DiskStorage(settings.STORAGE_DIR)
    engine = make_engine(settings.DATABASE_URL)
    try:
        async with make_sessionmaker(engine)() as session:
            # first: an interrupted first start left rows whose files are gone
            restored = await restore_files(session, storage, files, slug)
            print(f"Demo files written: {restored}", flush=True)
            if await is_complete(session, slug, manifest, set(files)):
                print("Demo data: complete", flush=True)
                return
            data = SeedInput("", "", "", "", slug, demo_only=True)
            for line in await run_seed(session, data, lambda: "", demo_only=True):
                print(line, flush=True)
            for line in await run_seed_demo(
                session,
                folder=folder,
                workspace_slug=slug,
                storage=storage,
                embedder=get_embedder(settings),
                settings=settings,
            ):
                print(line, flush=True)
    finally:
        await engine.dispose()


def main() -> None:
    set_public_address()
    import uvicorn
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config("alembic.ini"), "head")
    asyncio.run(prepare())
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host="127.0.0.1",
        port=8000,
        access_log=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
