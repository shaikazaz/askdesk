"""Load the starter glossary (SPEC D8) into a workspace, and add your own terms.

Existing terms are never changed (staff may have edited them). Safe to run twice.

    docker compose exec api python -m app.seed_glossary --workspace cse
    docker compose exec api python -m app.seed_glossary --workspace cse \\
        --add "ADC=AskDesk Demo College"
"""

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.database.session import make_engine, make_sessionmaker
from app.models import GlossaryTerm, Workspace
from app.services.rag.query.glossary import MAX_TERMS, TERM_PATTERN, term_key

DEFAULTS = Path(__file__).resolve().parent / "data" / "glossary_defaults.json"


def default_terms() -> list[tuple[str, str]]:
    data = json.loads(DEFAULTS.read_text(encoding="utf-8"))
    return [(t, e) for t, e in data["terms"]]


def parse_add(pairs: list[str]) -> list[tuple[str, str]]:
    out = []
    for pair in pairs:
        term, sep, meaning = pair.partition("=")
        term, meaning = " ".join(term.split()), " ".join(meaning.split())
        if not sep or not meaning or not TERM_PATTERN.fullmatch(term):
            raise SystemExit(f'--add needs "TERM=meaning": {pair!r}')
        out.append((term, meaning))
    return out


async def seed(session, workspace: Workspace, terms: list[tuple[str, str]]) -> int:
    rows = await session.execute(
        select(GlossaryTerm.term_key).where(GlossaryTerm.workspace_id == workspace.id)
    )
    existing = set(rows.scalars())
    added = 0
    for term, meaning in terms:
        key = term_key(term)
        if key in existing or len(existing) >= MAX_TERMS:
            continue
        session.add(
            GlossaryTerm(workspace_id=workspace.id, term=term, term_key=key, expansion=meaning)
        )
        existing.add(key)
        added += 1
    return added


async def _main(args: argparse.Namespace) -> int:
    terms = ([] if args.no_defaults else default_terms()) + parse_add(args.add)
    engine = make_engine(get_settings().DATABASE_URL)
    try:
        async with make_sessionmaker(engine)() as session:
            ws = await session.scalar(select(Workspace).where(Workspace.slug == args.workspace))
            if ws is None:
                print(f"Error: no workspace {args.workspace!r}")
                return 1
            added = await seed(session, ws, terms)
            await session.commit()
            print(f"{ws.slug}: {added} terms added")
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--add", action="append", default=[], help='"TERM=meaning" (repeatable)')
    parser.add_argument("--no-defaults", action="store_true", help="only the --add terms")
    return asyncio.run(_main(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
