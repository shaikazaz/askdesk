"""D92: a table row is an answer only when the question asks for what the row says.

On 25 Dec 2026 real circulars were asked about in short and Hinglish questions. The small AI
read "attendance 72% hai, exam de sakta?" as the fact "exam eligibility", and the row "Examination
Registration" was shown as the answer. Invented documents; the readings are the ones it gave."""

import datetime as dt

import pytest

from app.services.evidence import gather
from app.services.meaning import find
from tests.test_evidence import paper
from tests.test_meaning import ALL, EVEN, ODD, TITLE, Concepts, answer, no_kept_vectors, reading

__all__ = ["no_kept_vectors"]  # a fixture that runs by itself
IN_WINTER = dt.date(2031, 12, 20)
REVISED = """The even semester is revised as follows.
S. No.: 1., Details: Commencement of Classes, Earlier Date: 19.01.2032, \
Revised Date: 09.02.2032, Day: Monday"""


@pytest.mark.parametrize(
    ("question", "asked"),
    [
        ("40 classes hui, kitni miss kar sakta?", reading("facts", "classes")),
        ("attendance 72% hai, exam de sakta?", reading("facts", "end-term examinations")),
        ("Can I write the end-term exam with 72%?", reading("facts", "end-term examinations")),
        ("Am I eligible for the end-term examinations?", reading("facts", "end-term exam")),
        ("classes kyun band hai?", reading("facts", "commencement of classes")),
        ("Why was the start of classes date changed?", reading("facts", "start of classes")),
        ("How many classes can I miss?", reading("facts", "classes")),
        ("3 november ko chutti kyun thi?", reading("wrong_dates", "3 November")),
        ("why was 3 November a holiday", reading("wrong_dates", "3 November")),
        ("Was the campus open on 3 November?", reading("wrong_dates")),
        ("is 25th a holiday?", reading("facts", "25th")),
    ],
)
async def test_a_question_for_something_else_gets_no_row(question, asked):
    more = "Meetings\n" + "S. No.: 1., Name: 25th Board Meeting, Date: 30.09.2031, Day: Tuesday"
    text, meaning = await answer(question, asked, *ALL, more)
    assert text == "" and not (meaning.plan and meaning.plan.facts)


@pytest.mark.parametrize(
    ("question", "thing", "day"),
    [
        ("odd sem ke classes kab start honge?", "start of classes", "04.08.2031"),
        ("odd semester exam kab se hai?", "end-term examinations", "08.12.2031"),
        ("By when can I submit the LAB-1 marks, odd semester?", "enter LAB-1 marks", "22.09.2031"),
        ("Can I know the date of the 25th Board Meeting?", "25th Board Meeting", "30.09.2031"),
    ],
)
async def test_a_question_for_a_date_still_gets_its_row(question, thing, day):
    more = "Meetings\n" + "S. No.: 1., Name: 25th Board Meeting, Date: 30.09.2031, Day: Tuesday"
    _, meaning = await answer(question, reading("facts", thing), *ALL, more)
    assert meaning.plan and day in " ".join(f.text for f in meaning.plan.facts)


async def test_the_release_of_the_exam_schedule_is_not_the_exam():
    release = "S. No.: 9., Details: Date of Release of End-Term Examinations Schedule, \
Date: 27.10.2031, Day: Monday"
    without = "\n".join(x for x in ODD.splitlines() if "Window for End-Term" not in x)
    asked = reading("facts", "end-term examinations")
    question = "When do the end semester exams start?"
    text, _ = await answer(question, asked, f"{ODD}\n{release}")
    assert "08.12.2031" in text and "27.10.2031" not in text
    _, meaning = await answer(question, asked, f"{without}\n{release}")
    assert not (meaning.plan and meaning.plan.facts)
    text, _ = await answer(
        "When does the end-term exam schedule come out?",
        reading("facts", "release of end-term examinations schedule"),
        f"{ODD}\n{release}",
    )
    assert "27.10.2031" in text


@pytest.mark.parametrize("word", ["next sem", "agle sem", "the upcoming semester"])
async def test_the_next_semester_is_the_one_that_comes(word):
    asked = reading("facts", "start of classes")
    text, _ = await answer(f"{word} classes kab start honge?", asked, today=IN_WINTER)
    assert "19.01.2032" in text and "04.08.2031" not in text


async def test_next_is_never_a_date_that_is_over():
    asked = reading("facts", "start of classes")
    late = dt.date(2032, 7, 1)
    _, meaning = await answer("next sem classes kab start honge?", asked, today=late)
    assert not (meaning.plan and meaning.plan.facts)


async def test_a_revised_date_in_a_document_already_read_is_shown():
    """The circular with the new date was among the documents read, and only the others were
    searched for another date."""
    question = "When do classes start in the even semester?"
    pieces = dict(
        [
            paper(TITLE, dt.date(2031, 7, 1), (ODD, EVEN)),
            paper("Circular 15 - Revision of the Even Semester", dt.date(2031, 12, 11), (REVISED,)),
        ]
    )
    evidence = gather(question, pieces, years=None, also=[question])
    asked = reading("facts", "start of classes")
    plan = (await find(asked, question, evidence.pieces, Concepts())).plan
    assert [r.days for r in plan.conflicts] == [(dt.date(2032, 2, 9),)]
    assert plan.disputed and not plan.complete


async def test_the_grade_submission_is_no_other_date_of_the_exams():
    """It was listed under "Another document has another date" of the exams themselves."""
    question = "When are the end-term examinations in the even semester?"
    grades = "Even Semester\nS. No.: 1., Details: Window for End-Term Examinations Grade \
Submission, Date: 28.05.2032 09.06.2032, Day: Friday Wednesday\n\
S. No.: 2., Details: Window for Arrear End-Term Examinations, Date: 07.06.2032, Day: Monday"
    pieces = dict(
        [
            paper(TITLE, dt.date(2031, 7, 1), (ODD, EVEN)),
            paper("Examination Office Notice", dt.date(2031, 12, 11), (grades,)),
        ]
    )
    evidence = gather(question, pieces, years=None, also=[question])
    asked = reading("facts", "end-term examinations")
    plan = (await find(asked, question, evidence.pieces, Concepts())).plan
    assert plan.complete and plan.conflicts == []


@pytest.mark.parametrize(
    ("question", "told"),
    [
        ("When are the end-term examinations?", True),
        ("When are the end-term examinations in the even semester?", False),
    ],
)
async def test_one_semester_is_not_the_whole_answer(question, told):
    """Only the circular for the even semester was read out, and the exams of the odd one were
    three weeks away."""
    moved = "Odd Semester\nS. No.: 1., Programme: Degree 1, End-Term Examinations From: 05.01.2032"
    pieces = dict(
        [
            paper("Even Semester Dates", dt.date(2031, 12, 11), (EVEN,)),
            paper("Postponed Exams (Odd Sem)", dt.date(2031, 12, 9), (moved,)),
        ]
    )
    evidence = gather(question, pieces, years=None, also=[question])
    asked = reading("facts", "end-term examinations")
    by_meaning = (await find(asked, question, evidence.pieces, Concepts())).plan
    for plan in (evidence.plan, by_meaning):  # both ways to find a row
        assert "24.05.2032" in plan.facts[0].text
        assert ("For the odd semester see: Postponed Exams (Odd Sem)" in plan.note) is told


@pytest.mark.parametrize(
    ("said", "differs"),
    [
        ("The break ends on 24 January 2032. Founders Day, 26 January 2032, stays a holiday.", 0),
        ("The break ends on 24 January 2032. Founders Day moves to 27 January 2032.", 1),
        ("Founders Day moves from 26 January 2032 to 27 January 2032.", 1),
    ],
)
async def test_only_the_sentence_about_the_thing_gives_it_another_date(said, differs):
    day = "Even Semester\nS. No.: 1., Details: Founders Day, Date: 26.01.2032, Day: Monday"
    pieces = dict(
        [
            paper(TITLE, dt.date(2031, 7, 1), (day,)),
            paper("Circular 9", dt.date(2031, 12, 11), (said,)),
        ]
    )
    question = "On which day is Founders Day?"
    evidence = gather(question, pieces, years=None, also=[question])
    plan = (
        await find(reading("facts", "Founders Day"), question, evidence.pieces, Concepts())
    ).plan
    assert len(plan.conflicts) == differs
