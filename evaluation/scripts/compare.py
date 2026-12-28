"""Compare two eval reports (same set and mode): per-category before -> after, and the rows
that changed.

    docker compose run --rm api python -m evaluation.scripts.compare \
        dev-retrieval-baseline dev-retrieval-d5 --rows
A name without a folder is looked up in the dev and pilot report folders.
"""

import argparse
import json
from pathlib import Path

from evaluation.scripts.dataset import canonical_category
from evaluation.scripts.grading import compare_table
from evaluation.scripts.run import EVALS_DIR, PRIVATE_EVAL_DIR

RETRIEVAL_METRICS = ("hit@5", "mrr", "blocked", "offtopic_blocked", "nf_blocked")
ANSWER_METRICS = ("correct", "right_page", "not_found", "clarify", "lang_ok", "llm_calls")


def normalized(report: dict) -> dict:
    """Old reports say "clean" for factual rows (Prompt 8A)."""
    summary = {canonical_category(k): v for k, v in report["summary"].items()}
    records = [r | {"category": canonical_category(r["category"])} for r in report["records"]]
    return report | {"summary": summary, "records": records}


def _row_key(record: dict, mode: str):
    if mode == "retrieval":
        return (record.get("rank"), record.get("weak"), record.get("catalog_hit"))
    return (record.get("correct"), record.get("right_page"), record.get("answer_type"))


def changed_rows(before: dict, after: dict) -> list[str]:
    mode = after["mode"]
    old = {r["id"]: r for r in before["records"]}
    lines = []
    for record in after["records"]:
        prior = old.get(record["id"])
        if prior is None or _row_key(prior, mode) == _row_key(record, mode):
            continue
        lines.append(
            f"{record['id']:<10} {record['category']:<16} "
            f"{_row_key(prior, mode)} -> {_row_key(record, mode)}  {record['question'][:70]}"
        )
    return lines


def find_report(name: str) -> Path:
    path = Path(name)
    if path.exists():
        return path
    file = name if name.endswith(".json") else f"{name}.json"
    for folder in (EVALS_DIR / "reports", PRIVATE_EVAL_DIR / "reports"):
        if (folder / file).exists():
            return folder / file
    raise SystemExit(f"report not found: {name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--rows", action="store_true", help="also list the rows that changed")
    args = parser.parse_args(argv)
    before = normalized(json.loads(find_report(args.before).read_text(encoding="utf-8")))
    after = normalized(json.loads(find_report(args.after).read_text(encoding="utf-8")))
    if before["mode"] != after["mode"]:
        raise SystemExit("the two reports have different modes")
    metrics = RETRIEVAL_METRICS if after["mode"] == "retrieval" else ANSWER_METRICS
    print(compare_table(before["summary"], after["summary"], metrics))
    if args.rows:
        print("\nchanged rows (rank, weak, catalog) or (correct, page, type):")
        print("\n".join(changed_rows(before, after)) or "(none)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
