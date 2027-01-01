"""Which drafts to publish (Prompt 8B, 0.3): the questions members can't get answered
because their only right source is still a draft.

Compares a staff-view retrieval report (drafts previewed) with a member-view one and reads
each document's status from the database. NOTHING is published: the table is for the
owner to decide.

    docker compose run --rm api python -m evaluation.scripts.drafts \
        pilot-retrieval-v2-staff pilot-retrieval-v2-member

Prints (and writes to the pilot report folder, never committed):
- every question that is found for staff but not for members, and why;
- "publish this document -> these questions start working", one row per draft.
"""

import argparse
import asyncio
import json
from collections import defaultdict
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.models import Document, Workspace
from evaluation.scripts.compare import find_report
from evaluation.scripts.dataset import EvalRow, load_many
from evaluation.scripts.grading import row_expects
from evaluation.scripts.run import set_config


def why_lost(row: EvalRow, docs: list[tuple[str, str]]) -> tuple[str, list[str]]:
    """("draft-only", [draft titles]) when every acceptable source is unpublished, else
    ("ranking", []) (a published source exists, members just didn't get it in the top 5)."""
    expects = row_expects(row)
    matching = [(t, s) for t, s in docs if any(e.doc.lower() in t.lower() for e in expects)]
    if any(status == "published" for _, status in matching):
        return "ranking", []
    return "draft-only", sorted({t for t, s in matching if s == "draft"})


def publish_table(
    rows: list[EvalRow], staff: dict, member: dict, docs: list[tuple[str, str]]
) -> tuple[list[str], dict[str, list[str]]]:
    lost: list[str] = []
    by_doc: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        s, m = staff.get(row.id), member.get(row.id)
        if not s or not m or not s.get("scored") or not s.get("hit") or m.get("hit"):
            continue
        reason, drafts = why_lost(row, docs)
        alternatives = f" (any one of {len(drafts)})" if len(drafts) > 1 else ""
        lost.append(f"{row.id} [{row.category}] {row.question} -> {reason}{alternatives}")
        for title in drafts:
            by_doc[title].append(row.id + (alternatives and "*"))
    return lost, dict(sorted(by_doc.items(), key=lambda kv: -len(kv[1])))


def _hits(report: dict) -> dict[str, dict]:
    out = {}
    for r in report["records"]:
        hit = bool(r.get("catalog_hit")) or bool(r.get("rank") and r["rank"] <= 5)
        out[r["id"]] = {"scored": r.get("scored"), "hit": hit}
    return out


async def _documents(settings: Settings, slug: str) -> list[tuple[str, str]]:
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                select(Document.title, Document.status)
                .join(Workspace, Workspace.id == Document.workspace_id)
                .where(Workspace.slug == slug, Document.status != "replaced")
            )
            return [(t, s) for t, s in result.all()]
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("staff_report")
    parser.add_argument("member_report")
    parser.add_argument("--set", default="pilot", choices=("pilot", "demo"))
    args = parser.parse_args(argv)
    cfg = set_config(args.set)
    rows = load_many([cfg["folder"] / f"{cfg['name']}_{s}.jsonl" for s in ("dev", "test")])
    staff = _hits(json.loads(find_report(args.staff_report).read_text(encoding="utf-8")))
    member = _hits(json.loads(find_report(args.member_report).read_text(encoding="utf-8")))
    docs = asyncio.run(_documents(Settings(), cfg["workspace"]))
    lost, by_doc = publish_table(rows, staff, member, docs)
    lines = [
        "# Drafts vs what members see",
        "",
        f"Found for staff (drafts previewed) but not for members: {len(lost)} questions.",
        "",
        *[f"- {x}" for x in lost],
        "",
        "## Publish this document -> these questions start working",
        "(* = the question has more than one draft source; any one of them is enough)",
        "",
        "| document (draft) | questions |",
        "|---|---|",
        *[f"| {title} | {len(ids)}: {', '.join(ids)} |" for title, ids in by_doc.items()],
    ]
    text = "\n".join(lines) + "\n"
    out = Path(cfg["reports"]) / f"{cfg['name']}-publish-table.md"
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
