"""How often would the date check (DECISIONS D14) speak? No LLM calls.

1. Every chunk in the database (all workspaces, all statuses except replaced): each date
   printed with a weekday that doesn't match the calendar. These are the only dates that
   can ever get a note.
2. Every answer in every stored answer report (evaluation/reports, private/eval/reports): the
   notes the check would add, using the cited pages' chunk text.

    docker compose run --rm api python -m evaluation.scripts.datecheck_scan
"""

import asyncio
import json
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.models import Chunk, Document, Workspace
from app.services.rag.grounding.datecheck import WEEKDAY_FULL, date_warnings, printed_weekdays
from evaluation.scripts.run import EVALS_DIR, PRIVATE_EVAL_DIR


async def load_chunks(settings: Settings) -> list[tuple[str, str, int | None, str]]:
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                select(Workspace.slug, Document.title, Chunk.page, Chunk.content)
                .join(Document, Document.id == Chunk.document_id)
                .join(Workspace, Workspace.id == Document.workspace_id)
                .where(Document.status != "replaced")
            )
            return [tuple(r) for r in result.all()]
    finally:
        await engine.dispose()


def scan_chunks(chunks) -> list[str]:
    found = set()
    for slug, title, page, content in chunks:
        for day, weekday in printed_weekdays(content):
            if day.weekday() != weekday:
                found.add(
                    f"{slug} · {title} p{page}: {day.isoformat()} printed as "
                    f"{WEEKDAY_FULL[weekday]}, really {WEEKDAY_FULL[day.weekday()]}"
                )
    return sorted(found)


def replay_reports(chunks) -> tuple[int, list[str]]:
    by_page: dict[tuple[str, int | None], list[str]] = defaultdict(list)
    for _slug, title, page, content in chunks:
        by_page[(title, page)].append(content)
    answers, notes = 0, []
    for folder in (EVALS_DIR / "reports", PRIVATE_EVAL_DIR / "reports"):
        for path in sorted(folder.glob("*-answer-*.json")):
            if path.stem.endswith(("-judge", "-regraded")):
                continue
            report = json.loads(path.read_text(encoding="utf-8"))
            for record in report.get("records", []):
                if record.get("answer_type") not in ("answer", "verified"):
                    continue
                answers += 1
                content = record["content"].split("\n\nNote: the document lists")[0]
                texts = [s.get("text", "") for s in record.get("sources", [])]
                if not texts:
                    texts = [
                        t
                        for c in record.get("citations", [])
                        for t in by_page.get((c.get("title"), c.get("page")), [])
                    ]
                for note in date_warnings(content, texts):
                    notes.append(f"{path.stem} {record['id']}: {note}")
    return answers, notes


def main() -> int:
    chunks = asyncio.run(load_chunks(Settings()))
    wrong = scan_chunks(chunks)
    print(f"chunks scanned: {len(chunks)}; dates printed with a wrong weekday: {len(wrong)}")
    for line in wrong:
        print("  " + line)
    answers, notes = replay_reports(chunks)
    print(f"\nstored answers replayed: {answers}; notes the check would add: {len(notes)}")
    for line in notes:
        print("  " + line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
