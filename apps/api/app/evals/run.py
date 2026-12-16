"""Eval runner (SPEC H1, H2): retrieval scores (no LLM) or answer scores (real LLM).

Runs inside the api container, against the dev database, in ONE transaction that is rolled
back at the end: answers, conversations and the eval user are never saved.

    # retrieval only (fast, no LLM): hit@5, MRR, weak-gate counts per category
    docker compose run --rm api python -m app.evals.run --set dev --mode retrieval --label baseline
    # answers through Groq (free tier: 100 requests/day per model, 8000 tokens/minute)
    docker compose run --rm api python -m app.evals.run --set pilot --mode answer \
        --llm groq --sample 3 --label baseline
    # change a setting for one run (feature on/off):  --opt SEARCH_OR_FALLBACK=false

Sets:
  dev    evals/dev_questions.jsonl, public demo workspace, member view. Reports in
         evals/reports/ (committed).
  pilot  private/eval/pilot_questions.jsonl, pilot workspace, staff view with drafts
         (most pilot documents are still drafts). Reports in private/eval/reports/ (never
         committed: they hold real document titles and answers).
"""

import argparse
import asyncio
import datetime as dt
import json
import os
import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.core.security import utcnow
from app.evals.dataset import EvalRow, load_rows, sample
from app.evals.grading import (
    MRR_DEPTH,
    AnswerRecord,
    RetrievalRecord,
    as_dicts,
    grade_answer,
    markdown_table,
    score_retrieval,
    summarize_answers,
    summarize_retrieval,
)
from app.models import Conversation, Message, User, Workspace
from app.providers.factory import get_embedder, get_llm_chain
from app.services.answer import AskContext, answer_events
from app.services.permissions import Viewer
from app.services.prompts import today_in_kolkata
from app.services.retrieve import retrieve

EVALS_DIR = Path(os.environ.get("EVALS_DIR", "/evals"))
PRIVATE_EVAL_DIR = Path(os.environ.get("PRIVATE_EVAL_DIR", "/private_eval"))


def set_config(name: str) -> dict:
    if name == "dev":
        return {
            "workspace": "demo",
            "role": "member",
            "preview": False,
            "questions": EVALS_DIR / "dev_questions.jsonl",
            "reports": EVALS_DIR / "reports",
        }
    if name == "pilot":
        return {
            "workspace": "cse",
            "role": "staff",
            "preview": True,
            "questions": PRIVATE_EVAL_DIR / "pilot_questions.jsonl",
            "reports": PRIVATE_EVAL_DIR / "reports",
        }
    raise SystemExit(f"unknown set {name!r}")


def parse_opts(pairs: list[str]) -> dict[str, str]:
    out = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key.isupper():
            raise SystemExit(f"--opt needs KEY=value with an upper-case setting name: {pair!r}")
        out[key] = value
    return out


def build_settings(args: argparse.Namespace) -> tuple[Settings, dict[str, str]]:
    overrides = parse_opts(args.opt)
    if args.llm:
        overrides["LLM_PROVIDERS"] = args.llm
    if args.groq_model:
        overrides["GROQ_MODEL"] = args.groq_model
    return Settings(**overrides), overrides  # type: ignore[arg-type]


async def _workspace(session: AsyncSession, slug: str) -> Workspace:
    workspace = await session.scalar(select(Workspace).where(Workspace.slug == slug))
    if workspace is None:
        raise SystemExit(f"no workspace {slug!r} in this database")
    return workspace


async def run_retrieval(
    session: AsyncSession, rows: list[EvalRow], cfg: dict, settings: Settings, ws: Workspace
) -> list[RetrievalRecord]:
    viewer = Viewer(workspace_id=ws.id, role=cfg["role"])
    embedder = get_embedder(settings)
    records = []
    for row in rows:
        found = await retrieve(
            session,
            viewer,
            row.question,
            settings=settings,
            embedder=embedder,
            today=row.today or today_in_kolkata(),
            preview_drafts=cfg["preview"],
        )
        hits = [(h.document.title, h.chunk.page) for h in found.result.candidates[:MRR_DEPTH]]
        record = score_retrieval(
            row,
            hits,
            weak=found.weak,
            catalog_titles=getattr(found, "catalog_titles", ()),
            queries=found.queries,
        )
        records.append(record)
        mark = "HIT " if record.hit else ("WEAK" if found.weak else "miss")
        print(f"{mark} {row.id:<10} {row.category:<16} rank={record.rank}", flush=True)
    return records


async def _answer_one(
    session: AsyncSession, row: EvalRow, cfg: dict, settings: Settings, ws: Workspace, user, chain
) -> tuple[dict, Message | None]:
    conversation = Conversation(workspace_id=ws.id, user_id=user.id, title=row.question[:200])
    session.add(conversation)
    await session.flush()
    question = Message(
        workspace_id=ws.id,
        conversation_id=conversation.id,
        role="user",
        content=row.question,
        created_at=utcnow(),
    )
    session.add(question)
    await session.commit()
    ctx = AskContext(
        session=session,
        settings=settings,
        chain=chain,
        embedder=get_embedder(settings),
        viewer=Viewer(workspace_id=ws.id, role=cfg["role"]),
        workspace=ws,
        conversation=conversation,
        user_message=question,
        history=[],
        preview_drafts=cfg["preview"],
        verified_matching=False,  # the eval measures search + answers, not verified answers
        today=row.today or today_in_kolkata(),
    )
    final: dict = {}
    async for event in answer_events(ctx):
        if event.name in ("done", "error"):
            final = event.data
    message = await session.get(Message, final["message_id"]) if final.get("message_id") else None
    return final, message


async def run_answers(
    session: AsyncSession,
    rows: list[EvalRow],
    cfg: dict,
    settings: Settings,
    ws: Workspace,
    args: argparse.Namespace,
) -> list[AnswerRecord]:
    user = User(
        workspace_id=ws.id,
        email="eval-runner@eval.invalid",
        password_hash=None,
        role=cfg["role"],
        is_active=True,
    )
    session.add(user)
    await session.flush()
    chain = get_llm_chain(settings)
    records = []
    for row in rows:
        for _attempt in range(4):
            final, message = await _answer_one(session, row, cfg, settings, ws, user, chain)
            if final.get("code") != "llm_unavailable":
                break
            print(f"     {row.id}: LLM unavailable (rate limit?), waiting 65 s", flush=True)
            await asyncio.sleep(65)
        answer_type = final.get("answer_type", "error")
        content = final.get("content") or final.get("message", "")
        citations = final.get("citations", [])
        correct, right_page, lang_ok = grade_answer(row, answer_type, content, citations)
        llm_called = bool(message and message.provider)
        records.append(
            AnswerRecord(
                id=row.id,
                category=row.category,
                question=row.question,
                answer_type=answer_type,
                correct=correct,
                right_page=right_page,
                lang_ok=lang_ok,
                content=content,
                citations=[
                    {"marker": c.get("marker"), "title": c.get("title"), "page": c.get("page")}
                    for c in citations
                ],
                latency_ms=final.get("latency_ms"),
                model=final.get("model"),
                llm_called=llm_called,
            )
        )
        print(
            f"{'OK  ' if correct else 'BAD '} {row.id:<10} {row.category:<16} {answer_type:<9}"
            f" page={right_page}",
            flush=True,
        )
        if llm_called and message is not None:
            # Stay under the provider's tokens-per-minute limit (Groq free tier: 8000).
            tokens = (message.prompt_tokens or 0) + (message.completion_tokens or 0)
            await asyncio.sleep(max(args.sleep, tokens / args.tpm * 60 * 1.15))
    return records


def write_report(cfg: dict, args, overrides: dict, summary: dict, records: list) -> Path:
    out_dir = Path(args.out) if args.out else cfg["reports"]
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"{args.set}-{args.mode}-{args.label}"
    payload = {
        "set": args.set,
        "mode": args.mode,
        "label": args.label,
        "created": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "options": overrides,
        "sample_per_category": args.sample,
        "summary": summary,
        "records": as_dicts(records),
    }
    path = out_dir / f"{name}.json"
    path.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    md = [
        f"# Eval report: {name}",
        "",
        f"Created {payload['created']}; options {overrides or 'default'}; "
        f"sample per category {args.sample or 'all'}.",
        "",
        markdown_table(summary),
        "",
    ]
    (out_dir / f"{name}.md").write_text("\n".join(md), encoding="utf-8")
    return path


async def main_async(args: argparse.Namespace) -> int:
    cfg = set_config(args.set)
    settings, overrides = build_settings(args)
    rows = load_rows(Path(args.questions) if args.questions else cfg["questions"])
    if args.ids:
        wanted = set(args.ids.split(","))
        rows = [r for r in rows if r.id in wanted]
    rows = sample(rows, args.sample)
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    started = time.perf_counter()
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            session = AsyncSession(
                bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
            )
            try:
                ws = await _workspace(session, cfg["workspace"])
                if args.mode == "retrieval":
                    records: list = await run_retrieval(session, rows, cfg, settings, ws)
                    summary = summarize_retrieval(records)
                else:
                    records = await run_answers(session, rows, cfg, settings, ws, args)
                    summary = summarize_answers(records)
            finally:
                await session.close()
                await outer.rollback()  # nothing the eval did is kept
    finally:
        await engine.dispose()
    path = write_report(cfg, args, overrides, summary, records)
    print()
    print(markdown_table(summary))
    print(f"\n{len(rows)} rows in {time.perf_counter() - started:.0f} s; report: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", choices=("dev", "pilot"), required=True)
    parser.add_argument("--mode", choices=("retrieval", "answer"), default="retrieval")
    parser.add_argument("--label", default="run")
    parser.add_argument("--opt", action="append", default=[], help="SETTING=value (repeatable)")
    parser.add_argument("--llm", help="LLM_PROVIDERS for this run, e.g. groq")
    parser.add_argument("--groq-model", help="GROQ_MODEL for this run")
    parser.add_argument("--sample", type=int, help="first N rows of each category")
    parser.add_argument("--ids", help="only these row ids (comma separated)")
    parser.add_argument("--questions", help="question file (default: the set's file)")
    parser.add_argument("--out", help="report folder (default: the set's folder)")
    parser.add_argument("--sleep", type=float, default=3.0, help="seconds between LLM answers")
    parser.add_argument("--tpm", type=float, default=8000, help="provider tokens per minute")
    return asyncio.run(main_async(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
