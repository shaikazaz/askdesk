"""The classic engine against the AI engine (DECISIONS D90): the same questions, documents,
models and grading, one after the other.

    docker compose run --rm api python -m app.evals.engine_benchmark --set pilot \\
        --questions /private_eval/engine_questions.jsonl --llm groq

Paid models: --price-in and --price-out are the prices for a million tokens; look them up on
the provider's page. Free ones cost 0, but every call counts against the daily free limit.

--dry shows how many AI calls a run may need, without making one."""

import argparse
import json
import statistics
from collections.abc import Sequence
from pathlib import Path

from app.core.config import Settings
from app.evals import run
from app.evals.dataset import load_many

ENGINES = ("classic", "ai")


def _share(values: Sequence[float | bool | None]) -> str:
    known = [float(v) for v in values if v is not None]
    return f"{100 * sum(known) / len(known):.0f}% ({len(known)})" if known else "-"


def by_ai_engine(records: Sequence[dict]) -> int:
    """The rows the AI engine did itself. For the others it gave up (no provider, a limit, no
    valid reply) and the classic way answered."""
    return sum((r.get("checks") or {}).get("engine") == "ai" for r in records)


def _seconds(records: Sequence[dict], share: float) -> str:
    times = sorted(r["latency_ms"] / 1000 for r in records if r.get("latency_ms") is not None)
    if not times:
        return "-"
    return f"{times[min(len(times) - 1, int(share * len(times)))]:.1f} s"


def measures(records: Sequence[dict], price_in: float, price_out: float) -> dict[str, str]:
    """One column of the table. A row that ended in an error is wrong, not left out."""
    answered = [r for r in records if r["answer_type"] in ("answer", "verified")]
    calls = [r["llm_calls"] for r in records]
    tokens_in = sum(r["prompt_tokens"] for r in records)
    tokens_out = sum(r["completion_tokens"] for r in records)
    n = max(1, len(records))
    cost = (tokens_in * price_in + tokens_out * price_out) / 1_000_000
    routes: dict[str, int] = {}
    for r in records:
        routes[r.get("route") or "-"] = routes.get(r.get("route") or "-", 0) + 1
    return {
        "questions": str(len(records)),
        "accuracy (right answers)": _share([r["correct"] for r in records]),
        "asked facts in the answer": _share([r["complete"] for r in records]),
        "retrieval coverage (facts in the text the AI read)": _share(
            [r["coverage"] for r in records]
        ),
        "right page cited": _share([r["right_page"] for r in records]),
        "unsupported answers (of the answers given)": _share([r["unsafe"] for r in answered]),
        "wrongly 'not found'": str(sum(r["false_not_found"] for r in records)),
        "errors": str(sum(r["answer_type"] == "error" for r in records)),
        "AI calls for a question": f"{sum(calls) / n:.1f} (most {max(calls, default=0)})",
        "tokens for a question": f"{(tokens_in + tokens_out) / n:.0f}",
        "time, middle question": f"{_seconds(records, 0.5)}",
        "time, slowest tenth": f"{_seconds(records, 0.9)}",
        "estimated cost of 1,000 questions": f"{1000 * cost / n:.2f}",
        "done by the AI engine itself": f"{by_ai_engine(records)} of {len(records)}",
        "answered by": ", ".join(f"{k} {v}" for k, v in sorted(routes.items())),
    }


def table(columns: dict[str, dict[str, str]]) -> str:
    names = list(columns)
    lines = ["| | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
    for key in next(iter(columns.values())):
        lines.append(f"| {key} | " + " | ".join(columns[n][key] for n in names) + " |")
    return "\n".join(lines)


def differences(old: Sequence[dict], new: Sequence[dict]) -> list[str]:
    before = {r["id"]: r for r in old}
    return [
        f"- {r['id']}: {'right' if before[r['id']]['correct'] else 'wrong'} -> "
        f"{'right' if r['correct'] else 'wrong'} ({r['answer_type']}): {r['question'][:90]}"
        for r in new
        if r["id"] in before and before[r["id"]]["correct"] != r["correct"]
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", choices=("demo", "pilot"), required=True)
    parser.add_argument("--questions", help="question file (default: the set's dev file)")
    parser.add_argument("--llm", help="LLM_PROVIDERS for both engines, e.g. groq or ollama")
    parser.add_argument("--groq-model", help="one Groq model for both engines")
    parser.add_argument("--label", default="engines")
    parser.add_argument("--ids", help="only these row ids (comma separated)")
    parser.add_argument("--opt", action="append", default=[], help="SETTING=value, both engines")
    parser.add_argument("--price-in", type=float, default=0.0)
    parser.add_argument("--price-out", type=float, default=0.0)
    parser.add_argument("--resume", action="store_true", help="go on after a daily limit")
    parser.add_argument("--dry", action="store_true", help="only say how many calls it may need")
    args = parser.parse_args(argv)
    cfg = run.set_config(args.set)
    if args.dry:
        paths = [Path(args.questions)] if args.questions else run.question_files(cfg, "dev")
        n = len([r for r in load_many(paths) if not args.ids or r.id in args.ids.split(",")])
        most = Settings().AI_MAX_CALLS  # type: ignore[call-arg]
        print(
            f"{n} questions. classic: 0 to {2 * n} AI calls. ai: about {4 * n}, at most {most * n}."
        )
        return 0
    reports: dict[str, list[dict]] = {}
    stopped = 0
    for engine in ENGINES:
        label = f"{args.label}-{engine}"
        call = ["--set", args.set, "--mode", "answer", "--label", label, "--split", "dev"]
        call += ["--opt", f"ANSWER_ENGINE={engine}"]
        for pair in args.opt:
            call += ["--opt", pair]
        for flag in ("questions", "llm", "groq_model", "ids"):
            if value := getattr(args, flag):
                call += [f"--{flag.replace('_', '-')}", value]
        if args.resume:
            call.append("--resume")
        print(f"\n=== {engine} ===", flush=True)
        stopped = max(stopped, run.main(call))
        path = cfg["reports"] / f"{cfg['name']}-answer-{label}.json"
        reports[engine] = json.loads(path.read_text(encoding="utf-8"))["records"]
    # a daily limit may have stopped one of them: only questions both have answered count
    both = set.intersection(*({r["id"] for r in records} for records in reports.values()))
    reports = {k: [r for r in v if r["id"] in both] for k, v in reports.items()}
    text = table({k: measures(v, args.price_in, args.price_out) for k, v in reports.items()})
    changed = differences(*reports.values())
    text += "\n\nQuestions where the engines differ:\n" + ("\n".join(changed) or "none")
    done = by_ai_engine(reports["ai"])
    if done < len(both):
        text += (
            f"\n\nNOT A FULL COMPARISON: the AI engine did only {done} of {len(both)} questions "
            "itself. For the others it gave up and the classic way answered."
        )
    if stopped:
        text += f"\n\nSTOPPED EARLY: {len(both)} questions were answered by both engines."
    out = cfg["reports"] / f"{args.label}.md"
    out.write_text(text + "\n", encoding="utf-8")
    print(f"\n{text}\n\nreport: {out}")
    if times := [r["latency_ms"] for r in reports["ai"] if r.get("latency_ms")]:
        print(f"ai engine, average time: {statistics.mean(times) / 1000:.1f} s")
    return stopped


if __name__ == "__main__":
    raise SystemExit(main())
