"""Real numbers from the messages table (9E E6): answer times per provider and answer type,
answers per day, the not-found rate and the share of verified answers. Counts and
milliseconds only: no question or answer text is read or printed.

    docker compose exec api python scripts/perf_report.py --workspace demo --days 30

The numbers that matter come from the deployed demo (after Prompt 10); on a laptop they show
local Ollama speed.
"""

import argparse
import asyncio
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.database.session import make_engine, make_sessionmaker
from app.models import Message, Workspace


def _ms(value) -> str:
    return "-" if value is None else str(round(value))


def _share(part: int, total: int) -> str:
    return f"{part} of {total} ({100 * part / total:.1f}%)" if total else "0 of 0"


async def report(session: AsyncSession, *, workspace_slug: str, since: dt.date) -> str:
    ws = await session.scalar(select(Workspace).where(Workspace.slug == workspace_slug))
    if ws is None:
        raise ValueError(f"no workspace {workspace_slug!r}")
    start = dt.datetime.combine(since, dt.time(), tzinfo=dt.UTC)
    base = (Message.workspace_id == ws.id, Message.role == "assistant", Message.created_at >= start)
    p = func.percentile_cont
    rows = (
        await session.execute(
            select(
                Message.provider,
                Message.model,
                Message.answer_type,
                func.count(),
                p(0.5).within_group(Message.latency_ms),
                p(0.95).within_group(Message.latency_ms),
                p(0.5).within_group(Message.first_token_ms),
                p(0.95).within_group(Message.first_token_ms),
            )
            .where(*base)
            .group_by(Message.provider, Message.model, Message.answer_type)
            .order_by(func.count().desc())
        )
    ).all()
    total = sum(r[3] for r in rows)
    lines = [f"# AskDesk numbers: {ws.name} ({workspace_slug}), since {since.isoformat()}", ""]
    if not total:
        return "\n".join([*lines, "No answers in this period.", ""])
    lines += [
        "## Answer time (ms)",
        "",
        "| provider | model | answer type | answers | p50 | p95 | first text p50 "
        "| first text p95 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for provider, model, kind, n, p50, p95, f50, f95 in rows:
        lines.append(
            f"| {provider or 'none'} | {model or '-'} | {kind or '-'} | {n} | {_ms(p50)} | "
            f"{_ms(p95)} | {_ms(f50)} | {_ms(f95)} |"
        )
    day = func.date(func.timezone(text("'Asia/Kolkata'"), Message.created_at))
    per_day = (
        await session.execute(select(day, func.count()).where(*base).group_by(day).order_by(day))
    ).all()
    lines += ["", "## Answers per day (India time)", "", "| day | answers |", "|---|---|"]
    lines += [f"| {d.isoformat()} | {n} |" for d, n in per_day]
    count = {kind: sum(r[3] for r in rows if r[2] == kind) for kind in {r[2] for r in rows}}
    lines += [
        "",
        f"Not found: {_share(count.get('not_found', 0), total)}",
        f"Verified answers: {_share(count.get('verified', 0), total)}",
        f"Clarifying questions: {_share(count.get('clarify', 0), total)}",
        f"Errors (limits, outages): {_share(count.get('error', 0), total)}",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workspace", default="demo")
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args(argv)
    since = dt.date.today() - dt.timedelta(days=args.days)

    async def run() -> str:
        engine = make_engine(get_settings().DATABASE_URL)
        try:
            async with make_sessionmaker(engine)() as session:
                return await report(session, workspace_slug=args.workspace, since=since)
        finally:
            await engine.dispose()

    try:
        print(asyncio.run(run()))
    except ValueError as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
