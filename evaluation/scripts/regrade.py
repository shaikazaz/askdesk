"""Grade an earlier answer report again with the current question rows (SPEC H2).

A row's rules can be corrected after a run (Prompt 8B: pilot-043 must mention the Scopus
paper and must not say "PG student"). Before/after tables are only fair when both reports
are graded by the same rules, so the old report is graded again: the stored answer text,
answer type and citations are kept; only `correct`, `right_page` and `lang_ok` change.

    docker compose run --rm api \
        python -m evaluation.scripts.regrade pilot-answer-baseline --set pilot
writes <report>-regraded.json/.md next to it and prints the rows whose grade changed.
"""

import argparse
import json
from pathlib import Path

from evaluation.scripts.compare import find_report, normalized
from evaluation.scripts.dataset import EvalRow, load_many
from evaluation.scripts.grading import grade_answer, markdown_table, summarize_answers
from evaluation.scripts.run import set_config


def regrade(report: dict, rows: dict[str, EvalRow]) -> tuple[dict, list[str]]:
    from evaluation.scripts.grading import AnswerRecord

    changed: list[str] = []
    records = []
    for old in report["records"]:
        row = rows.get(old["id"])
        if row is None:
            continue  # the row was removed from the set
        correct, right_page, lang_ok = grade_answer(
            row, old["answer_type"], old["content"], old.get("citations", [])
        )
        if correct != old["correct"]:
            changed.append(f"{old['id']}: correct {old['correct']} -> {correct}")
        fields = AnswerRecord.__dataclass_fields__
        record = AnswerRecord(**{k: v for k, v in old.items() if k in fields})
        record.category = row.category
        record.correct, record.right_page, record.lang_ok = correct, right_page, lang_ok
        records.append(record)
    out = report | {
        "label": report["label"] + "-regraded",
        "summary": summarize_answers(records),
        "records": [r.__dict__ for r in records],
        "regraded": True,
    }
    return out, changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report")
    parser.add_argument("--set", choices=("demo", "dev", "pilot"), required=True)
    args = parser.parse_args(argv)
    cfg = set_config(args.set)
    rows = {
        r.id: r
        for r in load_many([cfg["folder"] / f"{cfg['name']}_{s}.jsonl" for s in ("dev", "test")])
    }
    path = find_report(args.report)
    report = normalized(json.loads(path.read_text(encoding="utf-8")))
    if report["mode"] != "answer":
        raise SystemExit("only answer reports are graded")
    out, changed = regrade(report, rows)
    target = path.with_name(path.stem + "-regraded.json")
    target.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    Path(target.with_suffix(".md")).write_text(
        f"# Eval report: {path.stem}-regraded\n\nGraded again with the current rows.\n\n"
        + markdown_table(out["summary"])
        + "\n",
        encoding="utf-8",
    )
    print(markdown_table(out["summary"]))
    print("\nchanged grades:\n" + ("\n".join(changed) or "(none)"))
    print(f"report: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
