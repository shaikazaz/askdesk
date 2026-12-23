"""What did AskDesk read in this file, and which records answer a question? (DECISIONS D86)

    python -m app.trace_document FILE.pdf [--title "Calendar AY 2026-27"] [--ask "question"]

For the people who run AskDesk: when an answer is wrong, look here first. It uses the same
steps as an upload (services/ingest.py, prepare) and the same rows as an answer
(services/evidence.py), but no database, no embeddings and no AI, and it stores nothing.

- per page: pieces, table rows, and what looks badly read (no text, rows without a table title);
- the dates and totals that look wrong in the document itself (services/date_audit.py);
- with --ask: the plan, the exact records, what is missing, and whether code answers alone.
"""

import argparse
import datetime as dt
import json
import sys
import uuid
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

from app.core.config import Settings, get_settings
from app.ingest.parsing import ParseError
from app.services.date_audit import audit
from app.services.evidence import gather
from app.services.focus import years_asked
from app.services.ingest import prepare
from app.services.plan import total_row
from app.services.rows import rows_of
from app.services.search import ROW_MARKER, SearchHit

MIN_PAGE_CHARS = 40


def read_file(path: Path, *, title: str, day: dt.date, settings: Settings) -> list[SearchHit]:
    """The text pieces of the file, as a question would find them."""
    made = prepare(
        path.read_bytes(),
        "application/pdf",
        title=title,
        doc_date=day,
        roll_pattern=None,
        settings=settings,
    )
    doc = SimpleNamespace(id=uuid.uuid4(), title=title, doc_date=day)
    return [
        SearchHit(
            SimpleNamespace(
                id=uuid.uuid4(), content=c.content, page=c.page, section=c.section,
                is_ocr=c.is_ocr, chunk_index=i,
            ),
            doc, 0.0, None, None, None,
        )
        for i, (c, embed) in enumerate(zip(made.chunks, made.embed_texts, strict=True))
        if ROW_MARKER not in embed  # single rows: copies for the search
    ]  # fmt: skip


def page_report(hits: Sequence[SearchHit]) -> list[dict]:
    rows = [r for r in rows_of(hits) if r.cells]
    pages: dict[int, dict] = defaultdict(lambda: {"characters": 0, "pieces": 0, "rows": 0})
    for hit in hits:
        page = pages[hit.chunk.page or 0]
        page["characters"] += len(hit.chunk.content)
        page["pieces"] += 1
        page["ocr"] = page.get("ocr", False) or hit.chunk.is_ocr
    for row in rows:
        pages[row.hit.chunk.page or 0]["rows"] += 1
    out = []
    for number in range(1, max(pages, default=0) + 1):
        page = pages[number]
        columns = {tuple(r.cells) for r in rows if r.hit.chunk.page == number}
        warnings = []
        if page["characters"] < MIN_PAGE_CHARS:
            warnings.append("almost no text: a scan, a picture, or part of the page before")
        if any(any(c.isdigit() for c in names[0]) and "/" in names[0] for names in columns):
            warnings.append("a date is used as a column name: the table header was not found")
        if page.get("ocr"):
            warnings.append("read from a picture (OCR): check numbers and dates")
        out.append(
            {"page": number, **page, "columns": sorted(" | ".join(c) for c in columns)}
            | {"needs_review": bool(warnings), "warnings": warnings}
        )
    return out


def document_checks(hits: Sequence[SearchHit]) -> dict:
    rows = rows_of(hits)
    found, read = audit(rows)
    return {
        "dates_read": read,
        "dates_that_look_wrong": [
            {"page": r.hit.chunk.page, "row": r.line() or r.text, "why": why} for r, why in found
        ],
        "totals_that_do_not_add_up": [
            {"page": r.hit.chunk.page, "printed": str(t.total), "parts_add_up_to": str(t.added)}
            for r in rows
            if (t := total_row(r)) and t.added != t.total
        ],
    }


def question_trace(question: str, hits: Sequence[SearchHit], today: dt.date) -> dict:
    years = years_asked(question, today)
    evidence = gather(question, {hits[0].document.id: hits}, years=years, also=[question])
    chosen = evidence.rows.rows if evidence.rows else evidence.plan.rows() if evidence.plan else []
    return {
        "question": question,
        "answered_by_code": evidence.direct,
        "records": [{"page": r.hit.chunk.page, "table": r.under, "cells": r.cells} for r in chosen],
        **evidence.trace(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("file", type=Path)
    parser.add_argument("--title", help="as in the library; default: the file name")
    parser.add_argument("--date", type=dt.date.fromisoformat, default=None, help="YYYY-MM-DD")
    parser.add_argument("--ask", action="append", default=[], help="can be given several times")
    args = parser.parse_args(argv)
    today = dt.datetime.now(dt.UTC).date()
    try:
        hits = read_file(
            args.file,
            title=args.title or args.file.stem,
            day=args.date or today,
            settings=get_settings(),
        )
    except (OSError, ParseError) as exc:
        print(f"Could not read {args.file.name}: {exc}", file=sys.stderr)
        return 1
    report: dict = {"file": args.file.name, "pages": page_report(hits)} | document_checks(hits)
    if args.ask:
        report["questions"] = [question_trace(q, hits, today) for q in args.ask]
    print(json.dumps(report, indent=1, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
