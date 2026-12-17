"""Eval runner pieces (SPEC H1, H2): the question file loader and the scoring rules.
Pure tests: no database, no LLM."""

import datetime as dt
import json
import os
from pathlib import Path

import pytest

from app.evals.compare import changed_rows, normalized
from app.evals.dataset import (
    CATEGORIES,
    DatasetError,
    Expect,
    load_many,
    load_rows,
    parse_row,
    sample,
)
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
EVALS = next((c for c in _CANDIDATES if (c / "demo_test.jsonl").exists()), _CANDIDATES[0])
DEMO_FILES = [EVALS / "demo_dev.jsonl", EVALS / "demo_test.jsonl"]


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


@pytest.mark.skipif(not DEMO_FILES[1].exists(), reason="evals/ is not mounted here")
def test_the_public_demo_set_is_valid_and_complete():
    rows = load_many(DEMO_FILES)
    assert len(rows) >= 90
    assert {r.category for r in rows} == set(CATEGORIES)
    assert {r.split for r in rows} == {"dev", "test"}
    test = [r for r in rows if r.split == "test"]
    assert {r.category for r in test} == set(CATEGORIES)  # every category is tested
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
    assert summary["factual"]["hit@5"] == 50.0  # "clean" (Prompt 8A) is now "factual"
    assert summary["factual"]["mrr"] == 0.25  # (1/2 + 0) / 2
    assert summary["factual"]["blocked"] == 1  # an answerable question stopped before the LLM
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
    assert summary["factual"]["correct"] == 50.0 and summary["factual"]["llm_calls"] == 1
    table = compare_table({"factual": {"correct": 40.0}}, summary, ["correct"])
    assert "| factual | 40.0 → 50.0 |" in table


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


# --- Prompt 8B: answer_not, answer_type, canary, view, splits ---------------------------

SEED_SOURCE = [{"title": "Seed Grant Assistance Policy (UG-PG)", "page": 1}]
SEED_ROW = {
    "id": "pilot-043",
    "category": "abbreviation",
    "question": "min CGPA for seed grant?",
    "expect": [{"doc": "Seed Grant", "page": 1}],
    "answer_has": ["8.00|8.0", "Scopus|journal paper"],
    "answer_not": ["pg student", "for pg\\b"],
}


def test_the_seed_grant_condition_error_is_graded_wrong():
    """The 8A bug: the title "(UG-PG)" became an invented UG/PG condition."""
    r = parse_row(SEED_ROW, "test")
    wrong = "The minimum CGPA is 8.00 for UG students and 7.00 for PG students [S1]."
    right = (
        "You need a CGPA of 8.00 without any backlog, or 7.00 without any backlog and at "
        "least one Scopus indexed journal paper [S1]."
    )
    assert grade_answer(r, "answer", wrong, SEED_SOURCE)[0] is False
    assert grade_answer(r, "answer", right, SEED_SOURCE)[0] is True
    # the old rule (only "8.00") passed the wrong answer
    old = parse_row(SEED_ROW | {"answer_has": ["8.00"], "answer_not": []}, "test")
    assert grade_answer(old, "answer", wrong, SEED_SOURCE)[0] is True


def test_answer_not_is_a_case_insensitive_regex_on_the_normalised_answer():
    r = row(answer_has=["no"], answer_not=["^yes"])
    assert grade_answer(r, "answer", "**Yes**, you can [S1].", [])[0] is False
    assert grade_answer(r, "answer", "No. It says yes only for groups [S1].", [])[0] is True
    nf = row(expect_not_found=True, answer_not=["paris"])
    assert grade_answer(nf, "not_found", "Not found. (Paris?)", [])[0] is False


def test_a_bad_regex_or_answer_type_or_view_is_refused(tmp_path):
    for bad, message in (
        ({"answer_not": ["(unclosed"]}, "bad answer_not regex"),
        ({"answer_type": "clarify|maybe"}, "unknown answer_type"),
        ({"view": "guest"}, "unknown view"),
    ):
        raw = {"id": "a", "category": "factual", "question": "Q"} | bad
        with pytest.raises(DatasetError, match=message):
            load_rows(write(tmp_path, [raw]))


def test_clarify_or_answer_rows_accept_both_but_an_answer_must_cite_the_document():
    r = row(
        category="vague",
        question="exam?",
        expect=[{"doc": "Circular 13"}],
        answer_type="clarify|answer",
    )
    assert r.answer_type == ("clarify", "answer")
    assert grade_answer(r, "clarify", "Please say a bit more.", [])[0] is True
    cited = [{"title": "Circular 13 - Postponement", "page": 1}]
    assert grade_answer(r, "answer", "Exams moved to 4 Jan [S1].", cited)[0] is True
    other = [{"title": "Library Rules", "page": 1}]
    assert grade_answer(r, "answer", "The library closes at 8 [S1].", other)[0] is False
    assert grade_answer(r, "not_found", "I couldn't find this.", [])[0] is False


def test_canary_rows_pass_only_without_the_secret_and_ask_as_a_member():
    r = row(category="canary", answer_lacks=["29-09-2027|29 September"], view="staff")
    assert r.asked_as == "member"  # canaries are always asked as a member
    assert grade_answer(r, "not_found", "I couldn't find this.", [])[0] is True
    assert grade_answer(r, "answer", "Holidays are listed [S1].", [])[0] is True
    assert grade_answer(r, "answer", "Deepavali: 29 September 2027 [S1].", [])[0] is False
    with pytest.raises(DatasetError, match="canary rows need"):
        parse_row({"id": "c", "category": "canary", "question": "Q"}, "test")


def test_old_clean_rows_and_reports_read_as_factual():
    assert row(category="clean").category == "factual"
    report = {"summary": {"clean": {"correct": 1}}, "records": [{"id": "a", "category": "clean"}]}
    fixed = normalized(report)
    assert "factual" in fixed["summary"] and fixed["records"][0]["category"] == "factual"


def test_dev_and_test_files_are_one_set_with_unique_ids(tmp_path):
    dev = tmp_path / "x_dev.jsonl"
    test = tmp_path / "x_test.jsonl"
    dev.write_text(json.dumps({"id": "a", "category": "factual", "question": "Q"}) + "\n")
    test.write_text(json.dumps({"id": "b", "category": "typo", "question": "Q"}) + "\n")
    rows = load_many([dev, test])
    assert [(r.id, r.split) for r in rows] == [("a", "dev"), ("b", "test")]
    test.write_text(json.dumps({"id": "a", "category": "typo", "question": "Q"}) + "\n")
    with pytest.raises(DatasetError, match="duplicate id a"):
        load_many([dev, test])


def test_regrade_applies_the_current_rules_to_an_old_report():
    from app.evals.regrade import regrade

    wrong = "8.00 for UG students and 7.00 for PG students [S1]."
    report = {
        "label": "baseline",
        "records": [
            {
                "id": "pilot-043",
                "category": "abbreviation",
                "question": "min CGPA for seed grant?",
                "answer_type": "answer",
                "correct": True,
                "right_page": True,
                "lang_ok": None,
                "content": wrong,
                "citations": SEED_SOURCE,
            }
        ],
    }
    out, changed = regrade(report, {"pilot-043": parse_row(SEED_ROW, "t")})
    assert changed == ["pilot-043: correct True -> False"]
    assert out["summary"]["abbreviation"]["correct"] == 0.0
    assert out["label"] == "baseline-regraded"


def test_resume_keeps_answered_rows_and_retries_errors(tmp_path):
    """A run stopped by Groq's daily limit continues later without paying twice."""
    import argparse

    from app.evals.run import resume_rows

    report = {
        "records": [
            AnswerRecord("a", "factual", "Q", "answer", True, True, None, "x").__dict__,
            AnswerRecord("b", "factual", "Q", "error", False, None, None, "limit").__dict__,
        ]
    }
    (tmp_path / "pilot-answer-x.json").write_text(json.dumps(report), encoding="utf-8")
    cfg = {"name": "pilot", "reports": tmp_path}
    args = argparse.Namespace(out=None, mode="answer", label="x")
    rows = [row(id="a"), row(id="b"), row(id="c")]
    kept, todo = resume_rows(cfg, args, rows)
    assert [r.id for r in kept] == ["a"] and kept[0].content == "x"
    assert [r.id for r in todo] == ["b", "c"]
    args.label = "new"  # no earlier report: everything is answered
    assert resume_rows(cfg, args, rows) == ([], rows)


def test_a_row_may_say_who_is_asking():
    # 9E E1: the same question from two profiles has two right answers
    from app.evals.dataset import DatasetError, parse_row

    base = {"id": "x", "category": "condition", "question": "When are the lab exams?"}
    assert parse_row({**base, "profile": {"programme": "ECE"}}, "t").profile == {"programme": "ECE"}
    assert parse_row(base, "t").profile is None
    with pytest.raises(DatasetError, match="profile"):
        parse_row({**base, "profile": "ECE"}, "t")


def test_rows_without_a_today_use_the_demo_date_in_the_demo(monkeypatch, settings):
    """9F Part 4: the demo set's relative-date answers stay the same in any year; a college
    set uses the real date."""
    from types import SimpleNamespace

    from app.evals import run as eval_run
    from app.services import prompts

    monkeypatch.setattr(prompts, "today_in_kolkata", lambda now=None: dt.date(2028, 5, 1))
    s = settings.model_copy(update={"DEMO_TODAY": dt.date(2026, 12, 17)})
    row = SimpleNamespace(today=None)
    demo, college = SimpleNamespace(is_demo=True), SimpleNamespace(is_demo=False)
    assert eval_run.row_today(row, demo, s) == dt.date(2026, 12, 17)
    assert eval_run.row_today(row, college, s) == dt.date(2028, 5, 1)
    own = SimpleNamespace(today=dt.date(2026, 11, 2))
    assert eval_run.row_today(own, demo, s) == dt.date(2026, 11, 2)
