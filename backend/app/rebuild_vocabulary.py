"""Rebuild the typo-matching vocabulary (SPEC D7) of one or every workspace.

Normally it is rebuilt automatically when documents are published, unpublished or deleted.
Run this once after the migration, or if the vocabulary seems out of date:

    docker compose exec api python -m app.rebuild_vocabulary            # every workspace
    docker compose exec api python -m app.rebuild_vocabulary --workspace cse
"""

import argparse
import asyncio

from sqlalchemy import func, select

from app.core.config import get_settings
from app.database.session import make_engine, make_sessionmaker
from app.models import SearchTerm, Workspace
from app.services.rag.query.vocabulary import refresh_vocabulary


async def _main(slug: str | None) -> int:
    engine = make_engine(get_settings().DATABASE_URL)
    try:
        async with make_sessionmaker(engine)() as session:
            query = select(Workspace).order_by(Workspace.slug)
            if slug:
                query = query.where(Workspace.slug == slug)
            workspaces = list((await session.execute(query)).scalars())
            if not workspaces:
                print(f"Error: no workspace {slug!r}")
                return 1
            for ws in workspaces:
                await refresh_vocabulary(session, ws.id)
                count = await session.scalar(
                    select(func.count()).where(SearchTerm.workspace_id == ws.id)
                )
                print(f"{ws.slug}: {count} words")
            await session.commit()
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", help="workspace slug (default: every workspace)")
    return asyncio.run(_main(parser.parse_args(argv).workspace))


if __name__ == "__main__":
    raise SystemExit(main())
