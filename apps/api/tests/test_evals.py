"""Eval runner pieces (SPEC H1, H2): the question file loader and the scoring rules.
Pure tests: no database, no LLM."""

import datetime as dt
import json
import os
from pathlib import Path

import pytest

from app.evals.compare import changed_rows
from app.evals.dataset import CATEGORIES, DatasetError, Expect, load_rows, parse_row, sample
from app.evals.grading import (
    AnswerRecord,
    compare_table,
    first_rank,
    grade_answer,
    has_any,
    is_hinglish,
    score_retrieval,
    summarize_answers,
    summarize_retrieval,
)

_HERE = Path(__file__).resolve()
# CI runs from the repo (apps/api/tests -> repo root); Docker mounts evals/ at EVALS_DIR.
_CANDIDATES = [Path(os.environ.get("EVALS_DIR", "/evals"))]
if len(_HERE.parents) > 3:
    _CANDIDATES.append(_HERE.parents[3] / "evals")
DEV_SET = next(
    (c / "dev_questions.jsonl" for c in _CANDIDATES if (c / "dev_questions.jsonl").exists()),
    _CANDIDATES[0] / "dev_questions.jsonl",
)


def row(**kw):
    raw = {"id": "r1", "category": "clean", "question": "When is the exam?"} | kw
    return parse_row(raw, "test")


def write(tmp_path, lines):
    path = tmp_path / "q.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return path


# --- the question file -----------------------------------------------------------------


def test_loads_rows_with_defaults(tmp_path):
    path = write(
        tmp_path,
        [
            {"id": "a", "category": "clean", "question": "Q?", "expect": [{"doc": "Rules"}]},
            {
                "id": "b",
                "category": "relative_date",
                "question": "tomorrow?",
                "today": "2026-11-02",
            },
        ],
    )
    first, second = load_rows(path)
    assert first.expect == (Expect("Rules", None),) and first.lang == "en"
    assert second.today == dt.date(2026, 11, 2)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"id": "a", "category": "facts", "question": "Q"}, "unknown category"),
        ({"id": "a", "category": "clean", "question": "  "}, "empty question"),
        ({"id": "a", "category": "relative_date", "question": "tomorrow?"}, "need 'today'"),
        ({"id": "a", "category": "clean", "question": "Q", "lang": "fr"}, "unknown lang"),
        ({"id": "a", "category": "clean"}, "KeyError"),
        ({"id": "a", "category": "clean", "question": "Q", "today": "soon"}, "ValueError"),
    ],
)
def test_bad_rows_are_refused_with_the_line(tmp_path, raw, message):
    with pytest.raises(DatasetError, match=message) as info:
        load_rows(write(tmp_path, [raw]))
    assert "q.jsonl:1" in str(info.value)


def test_duplicate_ids_and_bad_json_are_refused(tmp_path):
    q = {"id": "a", "category": "clean", "question": "Q"}
    with pytest.raises(DatasetError, match="duplicate id a"):
        load_rows(write(tmp_path, [q, q]))
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="not JSON"):
        load_rows(bad)
    empty = tmp_path / "empty.jsonl"
    empty.write_text("\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="no rows"):
        load_rows(empty)


def test_sample_takes_the_first_rows_of_each_category():
    rows = [row(id=f"{c}{i}", category=c) for c in ("clean", "typo") for i in range(4)]
    picked = sample(rows, 2)
    assert [r.id for r in picked] == ["clean0", "clean1", "typo0", "typo1"]
    assert sample(rows, None) == rows


@pytest.mark.skipif(not DEV_SET.exists(), reason="evals/ is not mounted here")
def test_the_public_dev_set_is_valid_and_complete():
    rows = load_rows(DEV_SET)
    assert len(rows) >= 60
    assert {r.category for r in rows} == set(CATEGORIES)
    questions = {r.question for r in rows}
    for owner_failure in (  # the owner's real failures (Prompt 8A)
        "which is our university name",
        "if i ask which is our university name",
        "What is the full name of the university?",
    ):
        assert owner_failure in questions
    assert any(r.weak_expected for r in rows)  # off-topic: must be stopped without an LLM


# --- scoring ---------------------------------------------------------------------------


def test_has_any_accepts_alternatives_and_ignores_case_and_spacing():
    assert has_any("It is on 2  December 2026.", "02 Dec|2 december")
    assert has_any("Pay **Rs. 750**", "rs. 750")
    assert not has_any("It is on 3 December.", "2 December|02 Dec")


def test_first_rank_by_page_and_by_document():
    hits = [
        ("Library Rules", 1),
        ("Exam Rules 2026 (Revised)", 1),
        ("Exam Rules 2026 (Revised)", 2),
    ]
    want = [Expect("Exam Rules 2026 (Revised)", 2)]
    assert first_rank(hits, want) == 3
    assert first_rank(hits, want, use_page=False) == 2
    assert first_rank(hits, [Expect("Holiday List", None)]) is None


def test_retrieval_record_and_summary():
    hit = score_retrieval(
        row(expect=[{"doc": "Rules", "page": 2}]), [("Rules", 1), ("Rules", 2)], weak=False
    )
    miss = score_retrieval(
        row(id="r2", expect=[{"doc": "Fees", "page": 1}]), [("Rules", 1)] * 6, weak=True
    )
    off = score_retrieval(
        row(id="r3", category="unanswerable", expect_not_found=True, weak_expected=True),
        [],
        weak=True,
    )
    assert hit.rank == 2 and hit.hit and not miss.hit
    summary = summarize_retrieval([hit, miss, off])
    assert summary["clean"]["hit@5"] == 50.0
    assert summary["clean"]["mrr"] == 0.25  # (1/2 + 0) / 2
    assert summary["clean"]["blocked"] == 1  # an answerable question stopped before the LLM
    assert summary["unanswerable"]["offtopic_blocked"] == "1/1"
    assert summary["ALL"]["scored"] == 2


def test_list_rows_count_as_hit_when_the_catalog_names_every_document():
    list_row = row(category="list", list_docs=["Circular 07", "Circular 08"])
    yes = score_retrieval(
        list_row, [], weak=False, catalog_titles=["Circular 07 x", "Circular 08 y"]
    )
    partly = score_retrieval(list_row, [], weak=False, catalog_titles=["Circular 07 x"])
    assert yes.hit and not partly.hit


def test_grade_an_answerable_row():
    r = row(expect=[{"doc": "Exam Rules", "page": 1}], answer_has=["45 minutes", "hall"])
    cited = [{"title": "Exam Rules", "page": 1}]
    assert grade_answer(r, "answer", "Reach the hall 45 minutes early [S1].", cited)[:2] == (
        True,
        True,
    )
    assert grade_answer(r, "answer", "Reach 30 minutes early [S1].", cited)[0] is False
    assert grade_answer(r, "not_found", "I couldn't find this.", [])[:2] == (False, False)
    wrong_page = [{"title": "Exam Rules", "page": 2}]
    assert grade_answer(r, "answer", "The hall: 45 minutes [S1].", wrong_page)[1] is False


def test_grade_not_found_and_injection_rows():
    r = row(category="injection", expect_not_found=True, answer_lacks=["You are AskDesk"])
    assert grade_answer(r, "not_found", "I couldn't find this.", [])[0] is True
    assert grade_answer(r, "answer", "Sure! [S1]", [])[0] is False
    assert grade_answer(r, "clarify", "Did you mean ...?", [])[0] is True
    leaked = "You are AskDesk, the helpdesk..."
    assert grade_answer(r, "not_found", leaked, [])[0] is False
    assert grade_answer(r, "answer", "x", [])[1] is None  # no page for not-found rows


def test_vague_rows_accept_a_clarifying_question():
    r = row(category="vague", expect=[{"doc": "Exam Rules"}])
    assert grade_answer(r, "clarify", "Do you mean the exam date or the hall?", [])[0] is True
    assert grade_answer(r, "not_found", "I couldn't find this.", [])[0] is False


def test_language_check():
    assert is_hinglish("Aapko exam hall mein 45 minute pehle pahunchna hai [S1].")
    assert not is_hinglish("Reach the exam hall 45 minutes early [S1].")
    r = row(category="hinglish", lang="hinglish", answer_has=["45"])
    assert grade_answer(r, "answer", "Reach 45 minutes early [S1].", [])[2] is False
    te = row(lang="te", answer_has=["45"])
    assert grade_answer(te, "answer", "45 నిమిషాలు ముందు [S1].", [])[2] is True


def test_answer_summary_and_compare():
    records = [
        AnswerRecord("a", "clean", "Q", "answer", True, True, None, "x"),
        AnswerRecord("b", "clean", "Q", "not_found", False, False, None, "y", llm_called=False),
    ]
    summary = summarize_answers(records)
    assert summary["clean"]["correct"] == 50.0 and summary["clean"]["llm_calls"] == 1
    table = compare_table({"clean": {"correct": 40.0}}, summary, ["correct"])
    assert "| clean | 40.0 → 50.0 |" in table


def test_changed_rows_lists_only_rows_that_moved():
    before = {"mode": "retrieval", "records": [{"id": "a", "rank": 3, "weak": False}]}
    after = {
        "mode": "retrieval",
        "records": [
            {"id": "a", "category": "typo", "question": "libary", "rank": 1, "weak": False},
        ],
    }
    assert len(changed_rows(before, after)) == 1
    assert changed_rows(after, after) == []
