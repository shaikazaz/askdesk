"""Hand grading of the test split (SPEC H2): the CSV and the agreement count."""

from app.services.csv_safe import to_csv
from evaluation.scripts.dataset import parse_row
from evaluation.scripts.handgrade import HEADER, agreement, expected_text, make_rows


def rows():
    test = parse_row(
        {
            "id": "t1",
            "category": "factual",
            "question": "Q?",
            "answer_has": ["45 minutes|45 min"],
            "answer_not": ["^yes"],
        },
        "x",
        split="test",
    )
    dev = parse_row({"id": "d1", "category": "factual", "question": "Q2?"}, "x", split="dev")
    return {"t1": test, "d1": dev}


REPORT = {
    "records": [
        {
            "id": "t1",
            "category": "factual",
            "question": "Q?",
            "answer_type": "answer",
            "content": "=45 minutes [S1].",
            "correct": True,
            "citations": [{"marker": "S1", "title": "Exam Rules", "page": 1}],
        },
        {
            "id": "d1",
            "category": "factual",
            "question": "Q2?",
            "answer_type": "answer",
            "content": "x",
            "correct": False,
            "citations": [],
        },
    ]
}


def test_only_test_rows_go_into_the_csv_with_the_pre_grade():
    out = make_rows(REPORT, rows(), {"t1": ["correct", "says 45 minutes, page 1"]})
    assert len(out) == 1
    row = dict(zip(HEADER, out[0], strict=True))
    assert row["sources"] == "S1: Exam Rules p1"
    assert row["rule_grade"] == "correct"
    assert row["claude_grade"] == "correct" and row["owner_grade"] == ""
    assert "has: 45 minutes" in row["expected"] and "must not: ^yes" in row["expected"]
    assert "'[answer] =45" not in to_csv(HEADER, out)  # starts with "[", not a formula


def test_expected_text_for_a_not_found_row():
    row = parse_row(
        {"id": "n", "category": "near_miss", "question": "Q", "expect_not_found": True}, "x"
    )
    assert expected_text(row).startswith("NOT FOUND")


def test_agreement_counts_only_rows_the_owner_graded(tmp_path):
    path = tmp_path / "g.csv"
    data = [
        ["a", "correct", "correct"],
        ["b", "correct", "wrong"],
        ["c", "wrong", ""],
    ]
    text = "id,claude_grade,owner_grade\r\n" + "".join(",".join(r) + "\r\n" for r in data)
    path.write_text(text, encoding="utf-8-sig")
    result = agreement(path)
    assert result == {"owner_rows": 2, "agree": 1, "agreement": 50.0, "disagree": ["b"]}
