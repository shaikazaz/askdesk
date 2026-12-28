"""D81: questions made by code from a document's own text (evaluation/scripts/own_questions.py)."""

import datetime as dt
from types import SimpleNamespace

from evaluation.scripts.own_questions import make_rows, row_cells

TODAY = dt.date(2026, 2, 10)


def chunk(content, embed_text="", page=1):
    return SimpleNamespace(content=content, embed_text=embed_text or content, page=page)


def test_cells_keep_commas_inside_a_value():
    content = "Test: Glucose, fasting, Result: 88.6, Unit: mg/dL"
    assert row_cells(content, ["Test", "Result", "Unit"]) == {
        "Test": "Glucose, fasting", "Result": "88.6", "Unit": "mg/dL",
    }  # fmt: skip
    assert row_cells("no columns here", ["Test"]) == {}


def test_questions_come_from_rows_and_sentences_and_need_a_review():
    row = "S. No.: 8., Holiday: Deepavali, Date: 29.10.2027"
    chunks = [
        chunk(row, f"Holidays\nTable columns: S. No., Holiday, Date\n{row}", page=2),
        chunk("Every borrowed book must come back to the library within 14 days of the loan."),
        chunk("Short line 5."),
    ]
    rows = make_rows([(SimpleNamespace(title="Rules"), chunks)], per_document=6, today=TODAY)
    assert {r.note for r in rows} == {"needs_review"}
    table, fact = rows
    assert table.question == "In Rules, what is the Date of Deepavali?"
    assert table.answer_has == ("29.10.2027",) and table.expect[0].page == 2
    assert fact.answer_has == ("14",) and "14" not in fact.question
