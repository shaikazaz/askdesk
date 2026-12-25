"""D86: a question is split into the facts it needs, every fact is looked up in the table rows,
and code answers only when all of them were found (services/plan.py, rows.py, date_audit.py).
Invented documents of other worlds than a college: the rules know no document."""

import datetime as dt

import pytest
from sqlalchemy import select

from app.models import Message
from app.services.date_audit import asks_for_check, audit
from app.services.durations import with_right_day_counts
from app.services.evidence import gather
from app.services.plan import closest_facts, make_plan, total_row, words_of
from app.services.rows import rows_of
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks
from tests.test_evidence import paper


def task(name, day, weekday="Monday"):
    return f"Task: {name}, Date: {day}, Day: {weekday}"


ODD = "\n".join([
    "Odd Semester - 2031-32",
    task("Commencement of Training", "04.08.2031"),
    task("Last Date to Upload AUD-1 Report", "15.09.2031"),
    task("Last Date to Upload AUD-2 Report", "20.10.2031"),
    task("Last Day of Training", "24.11.2031"),
    task("Notice of Shortage", "01.12.2031"),
    task("Window for Final Inspections", "08.12.2031 12.12.2031", "Monday Friday"),
    task("Declaration of Ratings", "05.01.2032"),
])  # fmt: skip
EVEN = "\n".join([
    "Even Semester - 2031-32",
    task("Commencement of Training", "02.02.2032"),
    task("Last Date to Upload AUD-1 Report", "15.03.2032"),
    task("Last Date to Upload AUD-2 Report", "19.04.2032"),
    task("Last Day of Training", "17.05.2032"),
    task("Window for Final Inspections", "24.05.2032 28.05.2032", "Monday Friday"),
    task("Declaration of Ratings", "14.06.2032"),
])  # fmt: skip


def shifts(semester, counts, total):
    names = ("Aug-31", "Sep-31", "Oct-31") if semester == "Odd" else ("Feb-32", "Mar-32", "Apr-32")
    cells = ", ".join(f"{n}: {c}" for n, c in zip(names, counts, strict=True))
    return (
        f"Working Shifts of the {semester} Semester 2031-32\n"
        f"Weekday: Monday, {', '.join(f'{n}: 1' for n in names)}, Total Working Shifts: 3\n"
        f"Weekday: Total, {cells}, Total Working Shifts: {total}"
    )


PLAN = [ODD, EVEN, shifts("Odd", (20, 25, 25), 70), shifts("Even", (18, 22, 21), 64)]


def plant(*texts, title="Plant Calendar 2031-32", day=dt.date(2031, 7, 1)):
    return dict([paper(title, day, texts or PLAN)])


def text_of(plan):
    return plan.answer({r.hit.chunk.id: r.hit.chunk.page for r in plan.rows()})


# --- words and rows ----------------------------------------------------------------------------


def test_the_same_thing_in_other_words():
    assert words_of("when teaching ends") == words_of("Last Day of Classes")
    assert words_of("mid-term exams") == words_of("Midterm Examinations")
    assert words_of("CLA-1 marks") != words_of("CLA-2 marks")
    assert words_of("AY 2026-27") == frozenset()


def test_rows_know_the_title_of_their_table():
    rows = rows_of(next(iter(plant().values())))
    assert {r.under for r in rows[:7]} == {"Odd Semester - 2031-32"}
    assert rows[0].semester == "odd"
    assert rows[7].semester == "even"


# --- plans -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "List every AUD-1 and AUD-2 report deadline for both semesters",
        "What are all the AUD deadlines in both semesters?",
    ],
)
def test_numbered_items_for_both_semesters(question):
    plan = make_plan(question, plant())
    assert plan.complete
    text = text_of(plan)
    for day in ("15.09.2031", "20.10.2031", "15.03.2032", "19.04.2032"):
        assert day in text
    assert len(plan.facts) == 4
    assert text.index("15.09.2031") < text.index("20.10.2031") < text.index("15.03.2032")
    assert text.count("[S1]") == 2
    assert text.count("[S2]") == 2


def test_an_item_that_is_not_in_the_document_is_named_and_the_plan_is_not_complete():
    plan = make_plan("List the AUD-1, AUD-2 and AUD-3 deadlines of the odd semester", plant())
    assert not plan.complete
    assert plan.missing == ["AUD-3, odd semester"]


def test_several_fields_for_both_semesters():
    plan = make_plan(
        "Compare both semesters: when training starts, when training ends, the final inspection "
        "window and when ratings are announced",
        plant(),
    )
    assert plan.kind == "fields"
    assert plan.complete
    assert len(plan.facts) == 8
    assert "Window for Final Inspections: 08.12.2031 to 12.12.2031" in text_of(plan)


def test_what_happens_between_two_milestones():
    question = "After training ends, what activities take place until the ratings are declared?"
    plan = make_plan(question, plant())
    assert plan.kind == "range"
    assert plan.complete
    odd = [f.rows[0].name for f in plan.facts if "Odd" in f.group]
    assert odd == [
        "Last Day of Training",
        "Notice of Shortage",
        "Window for Final Inspections",
        "Declaration of Ratings",
    ]
    assert len(plan.facts) == 7


def test_totals_with_the_busiest_months_and_the_difference():
    question = "Compare the working shifts of both semesters: total, busiest months and difference"
    plan = make_plan(question, plant())
    assert plan.complete
    text = text_of(plan)
    assert "Total Working Shifts: 70" in text
    assert "Most: Sep-31 and Oct-31 (25 each)" in text
    assert "Most: Mar-32 (22)" in text
    assert "Together: 70 + 64 = 134 [S3][S4]" in text
    assert "Difference: 70 - 64 = 6" in text
    # 18 + 22 + 21 = 61: the document's own total is shown, with a warning
    assert "add up to 61, not to the printed total of 64" in text
    assert "add up to 70" not in text


def test_a_row_of_words_is_no_total():
    rows = rows_of(next(iter(plant().values())))
    assert total_row(rows[0]) is None


@pytest.mark.parametrize(
    "question",
    [
        "Who uploads the AUD-1 report before the deadline?",
        "What happens if I miss the AUD-1 deadline?",
        "How long is the final inspection window, and when are ratings declared?",
        "What is the salary of a trainer?",
        "Which department has the most employees?",
        "When are the parking fees due and when do ratings come out?",
    ],
)
def test_other_questions_are_left_to_the_ai(question):
    plan = make_plan(question, plant())
    assert plan is None or not plan.complete


BOARD = "\n".join([
    "Meetings",
    *(f"Meeting: {n} Safety Board Meeting, Date: {d}, Day: Monday"
      for n, d in (("4th", "07.07.2031"), ("5th", "06.10.2031"), ("6th", "12.01.2032"))),
    "Meeting: 9th Budget Board Meeting, Date: 13.10.2031, Day: Monday",
])  # fmt: skip


@pytest.mark.parametrize(
    ("question", "has", "has_not"),
    [
        ("When does training start in the even semester?", ["02.02.2032"], ["04.08.2031"]),
        ("When are ratings announced in the odd semester?", ["05.01.2032"], ["14.06.2032"]),
        ("When is the notice of shortage?", ["01.12.2031"], []),
        ("How many days is the final inspection window in the odd semester?",
         ["08.12.2031 to 12.12.2031", "5 calendar days"], ["24.05.2032"]),
        ("List all Safety Board meetings", ["07.07.2031", "06.10.2031", "12.01.2032"],
         ["13.10.2031"]),
        ("When is the Safety Board meeting in October 2031?", ["06.10.2031"], ["07.07.2031"]),
        ("When is the 5th Safety Board meeting?", ["06.10.2031"], ["12.01.2032"]),
        ("How many working shifts are there in the odd semester?", ["70"], ["64"]),
        ("How many working shifts are there in March 2032?", ["Mar-32: 22"], ["70", "64"]),
        ("When do the final inspections end in the odd semester?", ["08.12.2031 to 12.12.2031"],
         ["2032"]),
        ("How many days are there between the last day of training and the start of the final "
         "inspections in the odd semester?", ["14 days from 24.11.2031"], ["2032"]),
        ("How many days are there between the last day of training and the final inspections in "
         "the odd semester?", ["14 days from 24.11.2031", "to 08.12.2031", "13 in between"],
         ["2032"]),
    ],
)  # fmt: skip
def test_one_simple_fact(question, has, has_not):
    docs = plant(*PLAN, BOARD)
    evidence = gather(question, docs, years={2031}, also=[question])
    assert evidence.direct
    text = text_of(evidence.plan)
    assert all(h in text for h in has), text
    assert not any(h in text for h in has_not), text


EVENTS = "\n".join([
    "Name of the Event: Safety Fair, Office: Fire Office, From Date - To Date: 30.09.2031 "
    "02.10.2031, Day: Tuesday Thursday",
    "Name of the Event: Open Day, Office: Press Office, From Date - To Date: 20.10.2031, "
    "Day: Monday",
    "Name of the Event: Winter Fair, Office: Press Office, From Date - To Date: 01.11.2031, "
    "Day: Saturday",
])  # fmt: skip


@pytest.mark.parametrize(
    ("question", "has", "has_not"),
    [
        ("What is happening on 1 October 2031?", ["Safety Fair"], ["Open Day", "Winter Fair"]),
        ("What is on 20.10.2031?", ["Open Day", "AUD-2"], ["Safety Fair"]),
        ("Which events are there in October 2031?", ["Safety Fair", "Open Day"], ["Winter Fair"]),
        # D96: exact days were a limit that code could not read; now it can
        ("Which events are there from 1 to 10 October 2031?", ["Safety Fair"], ["Open Day"]),
        ("What happens in October and November 2031?", ["Open Day", "Winter Fair"], []),
    ],
)
def test_everything_on_a_day_or_in_a_month(question, has, has_not):
    evidence = gather(question, plant(*PLAN, EVENTS), years={2031}, also=[question])
    assert evidence.direct and evidence.plan.kind == "days"
    text = text_of(evidence.plan)
    assert all(h in text for h in has), text
    assert not any(h in text for h in has_not), text
    # a table without a title does not stand under the heading of the one before
    if "Semester" in text.split("entr")[1]:
        assert text.index("Other tables") < text.index(" Fair" if "Fair" in text else "Open Day")


@pytest.mark.parametrize(
    "question",
    [
        "What is on 21.10.2031?",  # nothing
        "What is on 20.10.2030?",
        "What happens in the first week of October 2031?",
        "Which music events are there in October 2031?",
        "What happened before October 2031?",
        "What must I pay in October 2031?",
        "Who runs the events in October 2031?",
    ],
)
def test_a_question_about_days_with_another_limit_goes_to_the_ai(question):
    evidence = gather(question, plant(*PLAN, EVENTS), years={2031}, also=[question])
    assert not evidence.direct


TERM = "Even Semester - AY 2031-32\n" + "\n".join([
    task("Commencement of Registration", "05.01.2032"),
    task("Final Inspection", "24.05.2032 29.05.2032"),
    task("Commencement of Training", "02.02.2032"),
])  # fmt: skip
SHIFTS = "Working Shifts for the Even Semester\n" + task("Night Shift Audit", "09.03.2032")


def test_a_semester_at_a_glance_is_its_whole_table_in_order_of_date():
    question = "Summarise the even semester for me"
    evidence = gather(question, plant(TERM, SHIFTS, EVENTS), years={2031}, also=[question])
    assert evidence.direct and evidence.plan.kind == "overview"
    text = text_of(evidence.plan)
    assert text.index("05.01.2032") < text.index("02.02.2032") < text.index("24.05.2032")
    assert "Night Shift" not in text and "Open Day" not in text


@pytest.mark.parametrize(
    "question",
    [
        "Summarise the calendar",
        "Summarise the inspection rules of the even semester",
        "Give me an overview of the odd semester",  # no such table
        "Why are the important dates of the even semester late?",
    ],
)
def test_other_summaries_go_to_the_ai(question):
    evidence = gather(question, plant(TERM, EVENTS), years={2031}, also=[question])
    assert not evidence.direct


def test_the_ai_gets_the_rows_of_the_day_when_the_question_asks_more():
    question = "Is there any training on 20 October 2031?"
    evidence = gather(question, plant(*PLAN, EVENTS), years={2031}, also=[question])
    assert not evidence.direct and evidence.plan.open
    pieces = " ".join(h.chunk.content for h in evidence.hits())
    assert "Open Day" in pieces and "AUD-2" in pieces and "Winter Fair" not in pieces
    assert {r.name for r in evidence.closest} >= {"Open Day"}


@pytest.mark.parametrize(
    ("question", "direct"),
    [
        ("According to the plant calendar, when does training end in the odd semester?", True),
        ("When does training end in the odd semester as per the Plant Calendar 2031-32?", True),
        ("Plant calendar: when does training end in the odd semester?", True),
        ("According to the harbour calendar, when does training end in the odd semester?", False),
        ("In the visitor notice, when does training end in the odd semester?", False),
    ],
)
def test_a_question_may_name_its_document(question, direct):
    evidence = gather(question, plant(), years={2031}, also=[question])
    assert evidence.direct == direct
    if direct:
        assert "24.11.2031" in text_of(evidence.plan)


def test_the_start_of_a_semester_is_the_start_of_classes():
    docs = plant("Even Semester\n" + "\n".join([
        task("Commencement of Registration", "05.01.2032"),
        task("Commencement of Classes", "02.02.2032"),
        task("Commencement of Summer Break", "14.06.2032"),
    ]))  # fmt: skip
    evidence = gather("When does the even semester start?", docs, years={2031})
    assert evidence.direct
    assert "02.02.2032" in text_of(evidence.plan)


@pytest.mark.parametrize(
    "question",
    [
        "When is the final inspection in 2029?",  # another year
        "When does the pilot training start?",  # not "Commencement of Training"
        "How many inspection days are there in the odd semester?",
        "What time does the final inspection start?",
        "When does training start in the 3rd semester?",
        "When is the inspection registration?",
        "When does the odd semester end?",  # training ends, but inspections follow
        "When is the board meeting?",  # two kinds of board
        "How many days are there between the strike and the final inspections?",
        "How many working days are there from the start to the end of training?",
        "How many days between the last day of training and the final inspections are rainy?",
        "How many working shifts are there in July 2032?",
    ],
)
def test_a_simple_question_that_does_not_fit_exactly_goes_to_the_ai(question):
    evidence = gather(question, plant(*PLAN, BOARD), years={2031}, also=[question])
    assert not evidence.direct, text_of(evidence.plan)


def test_a_row_for_one_kind_must_be_asked_for_by_name():
    docs = plant("Odd Semester\n" + "\n".join([
        task("Commencement of Registration", "05.01.2032"),
        task("Last Date for the Re-registration of Arrear Courses", "09.02.2032"),
        task("Regular & Arrear Inspections", "01.03.2032"),
    ]))  # fmt: skip
    open_question = gather("When does registration end in the odd semester?", docs, years={2031})
    assert not open_question.direct
    for question, day in (
        ("What is the last date for arrear course registration?", "09.02.2032"),
        ("When are the regular inspections?", "01.03.2032"),
    ):
        evidence = gather(question, docs, years={2031})
        assert evidence.direct and day in text_of(evidence.plan)


def test_two_rows_that_fit_equally_are_not_guessed():
    twice = "\n".join([
        "Odd Semester - 2031-32",
        task("Submission of Safety Form", "04.08.2031"),
        task("Submission of Health Form", "11.08.2031"),
        task("Declaration of Ratings", "05.01.2032"),
    ])  # fmt: skip
    plan = make_plan("When is the form submission and when are ratings declared?", plant(twice))
    assert plan is None or not plan.complete


def test_another_document_with_another_date_is_a_conflict():
    docs = plant() | dict(
        [paper("Circular 7", dt.date(2031, 11, 1),
               ["The declaration of ratings of the odd semester is on 12.01.2032."])]
    )  # fmt: skip
    plan = make_plan("When does training end and when are ratings declared?", docs)
    assert not plan.complete
    assert [r.hit.document.title for r in plan.conflicts] == ["Circular 7"]


def test_an_older_edition_is_not_used():
    old = ODD.replace("15.09.2031", "08.09.2031")
    docs = plant(title="Amended Plant Calendar 2031-32") | plant(old, day=dt.date(2031, 1, 1))
    question = "List the AUD-1 and AUD-2 deadlines of the odd semester"
    evidence = gather(question, docs, years={2031}, also=[question])
    assert evidence.direct
    assert "15.09.2031" in text_of(evidence.plan)
    assert "08.09.2031" not in text_of(evidence.plan)


# --- which dates look wrong --------------------------------------------------------------------

DIARY = "\n".join([
    "Events",
    task("Opening", "05.01.2032"),
    task("Tour", "12.01.2032"),
    task("Lecture", "19.01.2030", "Saturday"),
    task("Workshop", "26.01.2032", "Friday"),
    task("Fair", "31.02.2032", "Tuesday"),
    task("Camp", "09.02.2032 02.02.2032", "Monday Monday"),
    task("Concert", "16.02.2032"),
    task("Picnic", "23.02.2032"),
    task("Marathon", "01.03.2032"),
    task("Closing", "08.03.2032"),
])  # fmt: skip


def test_wrong_dates_are_reported_with_the_reason_and_not_corrected():
    rows = rows_of(next(iter(plant(DIARY).values())))
    found = {r.name: why for r, why in audit(rows)[0]}
    assert set(found) == {"Lecture", "Workshop", "Fair", "Camp"}
    assert "the rows around it are in 2032" in found["Lecture"]
    assert found["Workshop"] == "26.01.2032 is printed as Friday, but it is a Monday"
    assert found["Fair"] == "31.02.2032 is printed, but February has only 29 days"
    assert "ends before it starts" in found["Camp"]


def test_a_clean_document_has_no_findings():
    rows = rows_of(next(iter(plant().values())))
    assert audit(rows)[0] == []
    plan = make_plan("Which dates in this calendar look wrong?", plant(ODD))
    assert plan.complete
    assert "found none that look wrong" in text_of(plan)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Identify inconsistent or invalid dates in this document", True),
        ("Are there any printing mistakes in the dates?", True),
        ("What should I do if I entered a wrong date of birth?", False),
        ("When is the error handling workshop?", False),
        ("What is the last date?", False),
    ],
)
def test_when_a_date_check_is_asked(question, expected):
    assert asks_for_check(question) is expected


# --- nothing found, and day counts ---------------------------------------------------------------


def test_the_closest_facts_need_more_than_one_common_word():
    near = closest_facts("What is the hall-wise final inspection plan?", plant())
    assert [r.name for r in near] == ["Window for Final Inspections"] * 2
    assert closest_facts("What is the training fee?", plant()) == []


def test_a_wrong_day_count_is_corrected_and_the_line_stays():
    source = ["Window for Final Inspections, 24.05.2032 05.06.2032"]
    line = "Final inspections: 24.05.2032 to 05.06.2032 ({} calendar days) [S1]"
    assert with_right_day_counts(line.format(16), source) == line.format(13)
    assert with_right_day_counts(line.format(13), source) == line.format(13)
    working = line.format(16).replace("calendar", "working")
    assert with_right_day_counts(working, source) == working


# --- the whole way through the API ----------------------------------------------------------------


@pytest.fixture
async def workspace(db_session):
    return await make_workspace(db_session, name="Office")


@pytest.fixture
def sign_in(db_client, db_session, settings, workspace):
    async def member() -> None:
        user = await make_active_user(db_session, workspace)
        await log_in(db_client, db_session, settings, user)

    return member


async def test_a_complete_plan_is_answered_without_the_ai(
    app, db_client, db_session, workspace, sign_in
):
    await sign_in()
    await make_doc_with_chunks(db_session, workspace, PLAN, title="Plant Calendar")
    llm = use_llm(app, "never asked [S1].")
    _, events = await ask(
        db_client, "List every AUD-1 and AUD-2 report deadline for both semesters"
    )
    data = last(events)
    assert llm.calls == []
    assert data["answer_type"] == "answer"
    assert data["status"] == "COMPLETE"
    assert data["trace_id"]
    for day in ("15.09.2031", "20.10.2031", "15.03.2032", "19.04.2032"):
        assert day in data["content"]
    assert [c["shown"] for c in data["citations"]] == [1, 2]
    saved = await db_session.scalar(select(Message).where(Message.role == "assistant"))
    assert (saved.provider, saved.model) == ("askdesk", "table-rows")


async def test_drafts_and_staff_documents_never_reach_a_plan(
    app, db_client, db_session, workspace, sign_in
):
    await sign_in()
    await make_doc_with_chunks(db_session, workspace, PLAN, title="Plant Calendar", status="draft")
    await make_doc_with_chunks(
        db_session, workspace, PLAN, title="Plant Staff List", visibility="staff"
    )
    use_llm(app, "NOT_FOUND")
    _, events = await ask(
        db_client, "List every AUD-1 and AUD-2 report deadline for both semesters"
    )
    data = last(events)
    assert data["answer_type"] == "not_found"
    assert "2031" not in data["content"]


async def test_not_found_says_what_the_documents_do_have(
    app, db_client, db_session, workspace, sign_in
):
    await sign_in()
    await make_doc_with_chunks(db_session, workspace, PLAN, title="Plant Calendar")
    use_llm(app, "NOT_FOUND", "NOT_FOUND")
    question = "Hall-wise plan of the Window for Final Inspections of the odd semester 2031-32?"
    _, events = await ask(db_client, question)
    data = last(events)
    assert data["answer_type"] == "not_found"
    assert data["status"] == "NOT_AVAILABLE"
    assert "08.12.2031 to 12.12.2031" in data["content"]
    assert "24.05.2032" not in data["content"]
    assert "page 1" in data["content"]


@pytest.mark.parametrize(
    ("status", "visibility", "seen"),
    [("published", "everyone", True), ("published", "staff", False), ("draft", "everyone", False)],
)
async def test_every_document_the_reader_may_see_is_checked_for_another_date(
    app, db_client, db_session, workspace, sign_in, monkeypatch, status, visibility, seen
):
    """The other date stands in a document that is not among the best ones of the search."""
    monkeypatch.setattr("app.services.reading.ROW_DOCUMENTS", 1)
    await sign_in()
    await make_doc_with_chunks(db_session, workspace, PLAN, title="Plant Calendar")
    notice = "Rain notice\nThe pilot training of the odd semester will now end on 09 December 2031."
    await make_doc_with_chunks(
        db_session, workspace, [notice], title="Rain Notice", status=status, visibility=visibility
    )
    llm = use_llm(app, "never asked [S1].")
    question = "Plant Calendar: when is the Last Day of Training in the odd semester?"
    _, events = await ask(db_client, question)
    data = last(events)
    assert "24.11.2031" in data["content"]
    assert llm.calls == []
    assert ("09 December 2031" in data["content"]) == seen
    assert data["status"] == ("CONFLICT" if seen else "COMPLETE")


def test_another_break_is_not_another_date_of_this_break():
    plan = "Odd Semester\n" + task("Winter Break for Students", "07.12.2031 to 03.01.2032")
    storm = "Storm notice\nThursday, 04 November 2031 is declared a holiday for students."
    docs = plant(plan) | plant(storm, title="Storm Notice")
    assert gather("When is the winter break?", docs, years={2031}).direct


def test_a_corrected_date_is_named_and_the_old_one_does_not_count():
    """A notice prints "Printed as" and "Read as" in two columns: showing both dates without
    the column names was as good as a wrong answer."""
    notice = "Corrigendum\nS. No.: 6., Occasion: Harvest Feast, Printed as: 08.04.2032, Read as: "
    notice += "07.04.2032, Day: Wednesday"
    days = "Days off\n" + "\n".join([
        "S. No.: 5., Occasion: Spring Feast, Date: 26.03.2032, Day: Friday",
        "S. No.: 6., Occasion: Harvest Feast, Date: 08.04.2032, Day: Thursday",
    ])  # fmt: skip
    one = plant(notice, title="Corrigendum")
    text = text_of(gather("When is the Harvest Feast?", one, years={2031}).plan)
    assert "Printed as 08.04.2032, Read as 07.04.2032" in text
    # what is on the old day: nothing, in the corrected notice
    assert not gather("What is on 8 April 2032?", one, years={2031}).direct
    both = dict([paper("List of days off", dt.date(2031, 12, 1), [days]),
                 paper("Corrigendum", dt.date(2031, 12, 10), [notice])])  # fmt: skip
    evidence = gather("When is the Harvest Feast?", both, years={2031})
    assert evidence.plan.conflicts and "07.04.2032" in text_of(evidence.plan)
    assert not gather("When is the Spring Feast?", both, years={2031}).plan.conflicts


def test_a_letterhead_with_a_date_is_no_table_row():
    letter = "Works Office\nRef: WO/21, dated: 01 December 2031\nAll gates stay open."
    docs = plant(letter, title="Gate Notice") | plant(EVENTS)
    assert not gather("What is happening on 1 December 2031?", docs, years={2031}).direct


def test_the_same_feast_a_year_before_is_no_conflict():
    old = "Days off\n" + task("Harvest Feast", "18.04.2031")
    new = "Days off\n" + task("Harvest Feast", "07.04.2032")
    docs = dict([paper("Days off, new", dt.date(2031, 12, 1), [new]),
                 paper("Days off, old", dt.date(2030, 12, 1), [old])])  # fmt: skip
    assert gather("When is the Harvest Feast?", docs, years=None).plan.complete
