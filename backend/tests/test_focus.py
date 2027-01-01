"""D80: the year, the named documents and the parts of a question, read by code."""

import datetime as dt

import pytest

from app.services.rag.query.focus import (
    focus_ranking,
    is_other_year,
    named_documents,
    numbered_documents,
    question_parts,
    years_asked,
)

TODAY = dt.date(2026, 12, 22)
TITLES = [
    ("cal25", "2025-12-15 Academic Calendar AY 2025-26 (amended v3)"),
    ("cal26", "2026-07-02 Academic Calendar AY 2026-27"),
    ("amended", "Amended Academic Calendar for AY 2026-2027"),
    ("c13", "2026-12-06 Circular 13 - Postponement of End Semester Exams (Odd Sem)"),
    ("c14", "2026-12-09 Circular 14 - Revised Schedule, see Circular 13"),
    ("c02", "2026-08-20 Circular 02 - Change of Holiday"),
    ("n64", "2026-12-14 Notification 64 - Fee Payment"),
    ("att", "2026-08-24 Student Attendance Policy"),
    ("hol", "2026-12-01 List of Holidays 2027"),
]


@pytest.mark.parametrize(
    ("question", "years"),
    [
        ("When do the exams start?", {2026}),
        ("exams of AY 2027-28", {2027}),
        ("exams of 2026\u20132027", {2026}),
        ("holidays in 2027", {2026, 2027}),
        ("When were the exams last year?", None),
        ("What changed from the previous academic year?", None),
        ("how many holidays next sem", {2026}),
    ],
)
def test_years_asked(question, years):
    assert years_asked(question, TODAY) == years


def test_next_semester_can_be_in_the_next_academic_year():
    assert years_asked("when does next sem start", dt.date(2027, 5, 3)) == {2026, 2027}


def test_other_year_needs_a_year_in_the_title():
    assert is_other_year("Academic Calendar AY 2027-28", {2026})
    assert not is_other_year("Academic Calendar for AY 2026-2027", {2026})
    assert not is_other_year("Circular 14 - Revised Schedule", {2026})
    assert not is_other_year("List of Holidays 2027", {2026})
    assert not is_other_year("Academic Calendar AY 2027-28", None)


@pytest.mark.parametrize(
    ("question", "found"),
    [
        ("according to circular 14 provide the dates", ["c14"]),
        ("Compare circulars 13 and 14", ["c13", "c14"]),
        ("What does Circular No. 2 say?", ["c02"]),
        ("notification 64 late fee", ["n64"]),
        ("What does Circular 17 say?", []),
        (
            "compare the amended academic calendar with Circular 14",
            ["amended", "c14"],
        ),
        ("which days are in the list of holidays 2027", ["hol"]),
        ("what does the academic calendar say", ["cal26"]),
        ("student attendance shortage", []),
        ("student attendance policy rules", ["att"]),
        ("when are the end semester exams in the odd sem", []),
    ],
)
def test_named_documents(question, found):
    assert sorted(named_documents(question, TITLES, {2026})) == sorted(found)


def test_a_date_after_a_circular_number_is_not_another_circular():
    assert numbered_documents("Circular 14 and 15 January 2027") == {("circular", 14)}


def test_parts_carry_what_the_question_fixes():
    q = "What is the registration window for the odd semester and when are the actual exams?"
    assert question_parts(q) == [
        "What is the registration window for the odd semester",
        "when are the actual exams odd semester",
    ]


def test_both_semesters_are_searched_apart():
    parts = question_parts("compare the exam schedule for both semesters with total days")
    assert parts == [
        "compare the exam schedule for with total days odd semester",
        "compare the exam schedule for with total days even semester",
    ]
    assert (
        len(question_parts("When do classes start in the odd semester and in the even one?")) == 2
    )


@pytest.mark.parametrize(
    "question", ["When do the exams start?", "exam dates?", "bus and hostel fee", "OD and ML rules"]
)
def test_a_single_question_has_no_parts(question):
    assert question_parts(question) == []


def test_ranking_moves_and_never_drops():
    hits = [("a", "Academic Calendar AY 2027-28"), ("b", "Circular 9"), ("c", "Fees")]
    named = [
        [("n1", "Circular 14"), ("n2", "Circular 14")],
        [("m1", "Academic Calendar AY 2025-26")],
    ]
    out = focus_ranking(hits, named, title_of=lambda h: h[1], key_of=lambda h: h[0], years={2026})
    # a named document stays on top even if it is another year's
    assert [h[0] for h in out] == ["n1", "m1", "n2", "b", "c", "a"]
