"""Hand grading of the TEST split through a CSV (SPEC H2).

    # 1. a CSV of every test row of an answer report (Claude pre-grades it)
    docker compose run --rm api python -m evaluation.scripts.handgrade make pilot-answer-v2-test
    # 2. after the owner fills in owner_grade for some rows: how often both agree
    docker compose run --rm api python -m evaluation.scripts.handgrade agreement FILE.csv

Columns: id, category, question, answer, sources (title + page), expected (what the row
checks), rule_grade (the automatic rule), claude_grade + claude_reason (pre-grade),
owner_grade + owner_note (the owner's spot check). Grades: correct | partly | wrong.
Pilot CSVs stay in private/eval/reports (never committed).
"""

import argparse
import csv
import json
from pathlib import Path

from app.services.csv_safe import to_csv
from evaluation.scripts.compare import find_report
from evaluation.scripts.dataset import EvalRow, load_many
from evaluation.scripts.run import set_config

GRADES = ("correct", "partly", "wrong")
HEADER = (
    "id",
    "category",
    "question",
    "answer",
    "sources",
    "expected",
    "rule_grade",
    "claude_grade",
    "claude_reason",
    "owner_grade",
    "owner_note",
)


def expected_text(row: EvalRow) -> str:
    parts = []
    if row.expect_not_found:
        parts.append("NOT FOUND")
    if row.answer_has:
        parts.append("has: " + " ; ".join(a.split("|")[0] for a in row.answer_has))
    if row.answer_not:
        parts.append("must not: " + " ; ".join(row.answer_not))
    if row.answer_lacks:
        parts.append("lacks: " + " ; ".join(a.split("|")[0] for a in row.answer_lacks))
    if row.answer_type:
        parts.append("type: " + "|".join(row.answer_type))
    if row.note:
        parts.append(row.note)
    return " | ".join(parts)


def sources_text(record: dict) -> str:
    return "; ".join(
        f"{c.get('marker')}: {c.get('title')}" + (f" p{c['page']}" if c.get("page") else "")
        for c in record.get("citations", [])
    )


def make_rows(report: dict, rows: dict[str, EvalRow], grades: dict | None = None) -> list[list]:
    grades = grades or {}
    out = []
    for record in report["records"]:
        row = rows.get(record["id"])
        if row is None or row.split != "test":
            continue
        grade, reason = grades.get(record["id"], ("", ""))
        out.append(
            [
                record["id"],
                record["category"],
                record["question"],
                f"[{record['answer_type']}] {record['content']}",
                sources_text(record),
                expected_text(row),
                "correct" if record["correct"] else "wrong",
                grade,
                reason,
                "",
                "",
            ]
        )
    return out


def agreement(path: Path) -> dict:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("owner_grade") or "").strip()]
    both = [r for r in rows if (r.get("claude_grade") or "").strip()]
    same = [
        r for r in both if r["claude_grade"].strip().lower() == r["owner_grade"].strip().lower()
    ]
    return {
        "owner_rows": len(rows),
        "agree": len(same),
        "agreement": round(100 * len(same) / len(both), 1) if both else None,
        "disagree": [r["id"] for r in both if r not in same],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    make = sub.add_parser("make")
    make.add_argument("report")
    make.add_argument("--grades", help="JSON {id: [grade, reason]} to pre-fill claude_grade")
    agree = sub.add_parser("agreement")
    agree.add_argument("csv")
    args = parser.parse_args(argv)
    if args.command == "agreement":
        print(json.dumps(agreement(Path(args.csv)), indent=1))
        return 0
    path = find_report(args.report)
    report = json.loads(path.read_text(encoding="utf-8"))
    cfg = set_config(report["set"])
    rows = {
        r.id: r
        for r in load_many([cfg["folder"] / f"{cfg['name']}_{s}.jsonl" for s in ("dev", "test")])
    }
    grades = json.loads(Path(args.grades).read_text(encoding="utf-8")) if args.grades else None
    if grades:
        bad = {i: g for i, (g, _) in grades.items() if g not in GRADES}
        if bad:
            raise SystemExit(f"unknown grades: {bad}")
    out = path.with_name(path.stem + "-handgrade.csv")
    # utf-8-sig: Excel on Windows reads the file as UTF-8 (Hindi, Telugu, ₹ stay readable)
    out.write_text(to_csv(HEADER, make_rows(report, rows, grades)), encoding="utf-8-sig")
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
