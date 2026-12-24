"""D89: the six failures of the owner's evaluation of 24 Dec 2026, one section each.
Every document here is invented: no date, office or event of a real calendar."""

import datetime as dt
import uuid

import pytest

from app.services.claims import named_in
from app.services.context import Source, build_context
from app.services.evidence import completed, gather
from app.services.grounding import ground_answer
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks
from tests.test_evidence import paper


def row(name, day, weekday=None):
    dates = [dt.datetime.strptime(d, "%d.%m.%Y") for d in day.split()]
    names = weekday or " ".join(f"{d:%A}" for d in dates)
    return f"Details: {name}, Date: {day}, Day: {names}"


def table(title, *rows):
    return "\n".join([title, *(f"S. No.: {i}., {r}" for i, r in enumerate(rows, start=1))])


def found(question, *texts, title="Harbour College Calendar AY 2031-32"):
    pieces = dict([paper(title, dt.date(2031, 7, 1), texts)])
    return gather(question, pieces, years=None, also=[question])


def text_of(evidence):
    sources = build_context(evidence.hits(), budget=10**6, keep_all=True).by_number()
    return completed("", evidence, sources)[0]


# --- 1 and 5: a printed date is never changed, and a year that can't be right is named ----------

FALL = table(
    "Odd Semester - AY 2031-32",
    row("Commencement of Classes", "04.08.2031"),
    row("Last Date to Enter QRT-1 Marks", "23.09.2031"),
    row("Last Date to Enter QRT-2 Marks", "03.11.2031"),
    row("Last Date to Enter QRT-3 Marks", "27.11.2031"),
    row("Last Day of Teaching", "28.11.2031"),
    row("Date of Result Declaration", "30.12.2031"),
)


def spring(finalized="05.01.2032", qrt2="29.04.2032", weekday=None):
    return table(
        "Even Semester - AY 2031-32",
        row("Commencement of Academic Registration", "30.12.2031"),
        row("Finalization of Timetable", finalized),
        row("Commencement of Classes", "26.01.2032"),
        row("Last Date to Enter QRT-1 Marks", "16.03.2032"),
        row("Window for Filling End-Term Feedback", "19.04.2032 27.04.2032"),
        row("Last Date to Enter QRT-2 Marks", qrt2, weekday),
        row("Last Date to Enter QRT-3 Marks", "19.05.2032"),
        row("Last Day of Teaching", "20.05.2032"),
    )


DEADLINES = (
    "Give me all six QRT-1, QRT-2 and QRT-3 marks submission deadlines for both semesters. "
    "Arrange them chronologically and flag any dates that appear inconsistent."
)


def test_a_misprinted_year_is_shown_as_printed_and_flagged():
    text = text_of(found(DEADLINES, FALL, spring(qrt2="29.04.2031", weekday="Thursday")))
    (line,) = [x for x in text.splitlines() if "29.04." in x]
    assert "QRT-2 Marks: 29.04.2031, Thursday" in line  # exactly as printed
    assert "29.04.2032" not in text  # never silently corrected
    assert "29.04.2031 is printed as Thursday, but it is a Tuesday" in line
    assert "the rows around it are in 2032" in line and "in a table for AY 2031-32" in line
    assert text.count("Please check") == 1  # and no other deadline is accused


def test_right_deadlines_get_no_warning():
    text = text_of(found(DEADLINES, FALL, spring()))
    assert "29.04.2032, Thursday" in text and "Please check" not in text
    assert "nothing looks wrong" in text


@pytest.mark.parametrize(
    "question",
    [
        "Scan the academic calendar and identify any date anomalies, incorrect weekdays or "
        "suspicious years.",
        "Find date anomalies in the academic calendar.",
        "Identify all inconsistent or invalid dates in this calendar.",
    ],
)
def test_the_scan_finds_a_wrong_year_also_over_new_year(question):
    """The weekday fits here on purpose: only the year is wrong."""
    wrong = spring(finalized="05.01.2031", qrt2="29.04.2031", weekday="Thursday")
    evidence = found(question, FALL, wrong)
    assert evidence.direct and evidence.plan.kind == "check"
    text = text_of(evidence)
    assert "05.01.2031 is printed, but the rows around it go from 30.12.2031 to 26.01.2032" in text
    assert "29.04.2031 is printed as Thursday, but it is a Tuesday" in text
    assert len([x for x in text.splitlines() if x.startswith("- ")]) == 2


def test_the_scan_accuses_no_right_calendar():
    text = text_of(found("Find date anomalies in the academic calendar.", FALL, spring()))
    assert "found none that look wrong" in text


# --- 2: sums of two tables, beside the totals they print ----------------------------------------


def grid(title, months, values, total):
    cells = ", ".join(f"{m}: {v}" for m, v in zip(months, values, strict=True))
    return f"{title}\nDay: Total Days, {cells}, Total Working days: {total}"


ODD_DAYS = grid(
    "Working Days for the Odd Semester - AY 2031-32",
    ["August-31", "September-31", "October-31", "November-31"],
    [18, 21, 20, 13],
    72,
)
EVEN_DAYS = grid(
    "Working Days for the Even Semester - AY 2031-32",
    ["January-32", "February-32", "March-32", "April-32"],
    ["05", 19, 22, 11],
    60,
)
COMPARE = (
    "Compare the monthly working days and printed totals for odd and even semesters. "
    "Calculate both monthly sums and identify any discrepancies."
)


def test_both_sums_both_totals_and_the_difference():
    evidence = found(COMPARE, ODD_DAYS, EVEN_DAYS)
    assert evidence.direct, evidence.route()
    text = text_of(evidence)
    for part in (
        "18 + 21 + 20 + 13 = 72",
        "The sum and the printed total are the same (72): no discrepancy",
        "5 + 19 + 22 + 11 = 57",
        "not to the printed total of 60 (difference 3)",
        "Sums of the parts together: 72 + 57 = 129",
        "Printed totals together: 72 + 60 = 132",
        "Difference between the printed totals and the sums: 132 - 129 = 3",
    ):
        assert part in text
    assert "[S1]" in text and "[S2]" in text  # both tables are cited


def test_one_table_alone_still_works():
    question = (
        "What are the monthly working days in the even semester from January to April 2032? "
        "Calculate the sum and compare it with the printed total."
    )
    text = text_of(found(question, ODD_DAYS, EVEN_DAYS))
    assert "= 57" in text and "60" in text and "72" not in text


def test_one_missing_table_is_not_hidden():
    assert not found(COMPARE, EVEN_DAYS).direct


# --- 3: a row that is valid for several kinds of courses -----------------------------------------

LONG_NAME = (
    "Last Date for Submission of Assessment Marks of Thesis/ Seminar/ Fieldwork/ Lab Courses"
)
AUTUMN = table(
    "Odd Semester - AY 2031-32",
    row("Last Date to Enter QRT-1 Marks", "23.09.2031"),
    row("Last Day of Teaching", "28.11.2031"),
    row(LONG_NAME, "01.12.2031"),
    row("Window for Grade Submission to the Office of Examinations", "08.12.2031 19.12.2031"),
)
SUMMER = table(
    "Even Semester - AY 2031-32",
    row("Last Day of Teaching", "20.05.2032"),
    row(LONG_NAME, "21.05.2032"),
)


@pytest.mark.parametrize(
    "question",
    [
        "What is the assessment marks submission deadline for both semesters?",
        "What are the assessment marks submission deadlines for thesis, seminar, fieldwork and "
        "lab courses in both semesters?",
        "When is the last date to submit assessment marks for lab courses in the odd and even "
        "semesters?",
    ],
)
def test_the_deadline_is_found_by_its_short_name(question):
    evidence = found(question, AUTUMN, SUMMER)
    assert evidence.direct, evidence.route()
    text = text_of(evidence)
    assert "01.12.2031, Monday" in text and "21.05.2032, Friday" in text
    assert len([x for x in text.splitlines() if x.startswith("- ")]) == 2


def test_beside_another_fact():
    question = "Give the last day of teaching and the assessment marks submission deadline."
    evidence = found(question, AUTUMN, SUMMER)
    assert evidence.direct
    assert all(d in text_of(evidence) for d in ("28.11.2031", "01.12.2031", "20.05.2032"))


def test_another_deadline_is_not_taken_for_it():
    evidence = found("What is the hostel marks submission deadline?", AUTUMN, SUMMER)
    assert not evidence.direct


# --- 4: the events of an office, by the name people use ----------------------------------------


def event(name, office, day):
    days = day if day[0].isalpha() else f"{day}, Day: x"
    return f"Name of the Event: {name}, Organized by: {office}, Date: {days}"


EVENTS = "\n".join(
    [
        "Events - AY 2031-32",
        event("Kite Day", "Directorate of Harbour Life", "06.01.2032"),
        event("Tide Talk", "Department of Oceanography", "15.01.2032"),
        event("Lantern Fest", "Directorate of Harbour Life", "12.02.2032"),
        event("Boat Race", "Directorate of Harbour Life", "20.03.2032"),
        event("Harbour Life Awards", "Office of the Principal", "18.02.2032"),
        event("Alumni Evening", "Office of the Principal", "February 2032"),  # no day yet
    ]
)


@pytest.mark.parametrize(
    "question",
    [
        "List all events organised by the Directorate of Harbour Life in January and February "
        "2032.",
        "List all events of the Directorate of Harbour Life in January and February 2032 in "
        "chronological order. Give the exact dates and weekdays.",
        "Which Harbour Life events are scheduled in January and February 2032? Give their dates "
        "and weekdays.",
        "Harbour Life events January to February 2032",
        "What Harbour Life events are planned for January-February 2032?",
    ],
)
def test_the_events_of_an_office_in_every_wording(question):
    evidence = found(question, EVENTS)
    assert evidence.direct and evidence.rows.named == "Directorate of Harbour Life"
    assert [r.name for r in evidence.rows.rows] == ["Kite Day", "Lantern Fest"]
    assert "Kite Day: 06.01.2032" in text_of(evidence)


def test_a_month_in_a_date_column_is_no_name():
    """The cause of the "Not Found": the cell "February 2032" was taken for the office."""
    evidence = found("Which Harbour Life events are there in January and February 2032?", EVENTS)
    assert evidence.rows and evidence.rows.named != "February 2032"


def test_a_department_the_other_way_round():
    evidence = found("What events does the Oceanography department have in January 2032?", EVENTS)
    assert [r.name for r in evidence.rows.rows] == ["Tide Talk"]


def test_a_real_limit_is_still_left_to_the_ai():
    question = "Which Harbour Life events in January and February 2032 are free for guests?"
    assert not found(question, EVENTS).direct


def test_another_document_that_moves_something_else_is_not_mentioned():
    ours = table(
        "Even Semester - AY 2031-32",
        row("Window for Filling End-Term Feedback", "19.04.2032 27.04.2032"),
        row("Examination Registration", "21.04.2032 30.04.2032"),
        row("Window for End-Term Examinations", "24.05.2032 05.06.2032"),
    )
    theirs = table(
        "Even Semester - AY 2031-32",
        row("Window for End-Term Examinations", "17.05.2032 29.05.2032"),
    )
    day = dt.date(2031, 12, 1)
    pieces = dict([paper("Calendar AY 2031-32", day, [ours]), paper("Circular 9", day, [theirs])])
    question = "Compare the end-term feedback window and examination registration, even semester."
    evidence = gather(question, pieces, years=None, also=[question])
    assert evidence.direct and evidence.differences == []
    assert "Circular 9" not in text_of(evidence)
    question = "When is the window for end-term examinations in the even semester?"
    both = text_of(gather(question, pieces, years=None, also=[question]))
    assert "24.05.2032" in both and "17.05.2032" in both  # asked for: both are shown


# --- 6: a date proves only what it stands there for -----------------------------------------------

GRID = "\n".join(
    [
        "Working Days for the Odd Semester - AY 2031-32",
        "Day: Tue, October-31: 7, 14, 21, 28, November-31: 4, 11, 18, 25, Total Working days: 8",
        "Day: Wed, October-31: 1, 8, 15, 22, November-31: 5, 12, 19, 26, Total Working days: 8",
    ]
)
EXAMS = table(
    "Even Semester - AY 2031-32",
    row("Window for End-Term Examinations", "24.05.2032 05.06.2032"),
    row("Harbour Museum Visit", "14.05.2032"),
)
PAPERS = "\n".join(
    [
        "End-Term Examination Timetable, Even Semester",
        "Subject: Database Management Systems, Date: 26.05.2032, Time: 10:00 am",
        "Subject: Operating Systems, Date: 28.05.2032, Time: 2:00 pm",
    ]
)
ASKED = (
    "Give me the exact date and time of the CSE end-term examination for Database Management "
    "System."
)


def grounded(question, answer, *texts):
    sources = {
        n: Source(n, uuid.uuid4(), uuid.uuid4(), "Harbour College Calendar", None, n, None, False,
                  text, f"[S{n}] Harbour College Calendar")
        for n, text in enumerate(texts, start=1)
    }  # fmt: skip
    return ground_answer(answer, sources, question=question).text


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        (ASKED, "It was first set for 12 November 2031 [S1]."),
        (ASKED, "The DBMS exam is on 12 November 2031 [S1]."),
        (ASKED, "- Date: 12 November 2031 [S1]"),
        (ASKED, "The end-term examination for Database Management System is on 24.05.2032 [S2]."),
        (ASKED, "The DBMS exam is on 24 May 2032 [S2]."),
        ("When is the physics exam?", "The physics exam is on 24 May 2032 [S2]."),
        ("exam date of operating systems?", "Operating systems exam: 24 May 2032 [S2]."),
        ("Is the DBMS exam on 12 November 2031?", "Yes, the DBMS exam is on 12 Nov 2031 [S1]."),
        ("When does the canteen open?", "The canteen opens on 24 May 2032 [S2]."),
        # the day stands in another month's column
        ("When is there a working day?", "14 November 2031 is a working day [S1]."),
    ],
)
def test_a_date_of_something_else_is_no_proof(question, answer):
    assert grounded(question, answer, GRID, EXAMS) == ""


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("Is 12 November 2031 a working day?", "Yes, 12 November 2031 is a working day [S1]."),
        ("When are the end-term exams?", "They run from 24 May 2032 to 5 June 2032 [S2]."),
        (ASKED, "The end-term examinations are from 24.05.2032 to 05.06.2032 [S2]."),
        ("When is the museum visit?", "The Harbour Museum visit is on 14 May 2032 [S2]."),
    ],
)
def test_a_supported_date_stays(question, answer):
    assert grounded(question, answer, GRID, EXAMS) == answer


def test_the_real_exam_with_its_time_stays_and_a_borrowed_time_goes():
    right = "The DBMS exam is on 26 May 2032 at 10:00 am [S1]."
    assert grounded(ASKED, right, PAPERS) == right
    assert grounded(ASKED, "The DBMS exam is on 26 May 2032 at 2:00 pm [S1].", PAPERS) == ""
    assert grounded(ASKED, "The DBMS exam is on 28 May 2032 at 2:00 pm [S1].", PAPERS) == ""


def test_the_name_in_a_question():
    assert named_in(ASKED)[0] == {"databas", "managem", "system"}
    assert named_in("When are the end-term exams of both semesters?") == (frozenset(), frozenset())


@pytest.fixture
async def workspace(db_session):
    return await make_workspace(db_session, name="Office")


@pytest.fixture
def sign_in(db_client, db_session, settings, workspace):
    async def member() -> None:
        user = await make_active_user(db_session, workspace)
        await log_in(db_client, db_session, settings, user)

    return member


async def test_the_copied_example_never_reaches_the_student(
    app, db_client, db_session, workspace, sign_in
):
    """The real case: a small model repeated the example of the prompt ("It was first set for
    12 November"), and the grid of working days "proved" it."""
    await make_doc_with_chunks(db_session, workspace, [GRID, EXAMS], title="Calendar AY 2031-32")
    await sign_in()
    copied = (
        "The DBMS exam is on 11 November 2031, changed by Circular 4 dated 30 Oct 2031 [S1]. "
        "It was first set for 12 November 2031 [S1]."
    )
    use_llm(app, copied, copied)
    _, events = await ask(db_client, ASKED)
    done = last(events)
    assert done["answer_type"] == "not_found"
    assert "November" not in done["content"]


def test_a_piece_inside_another_one_keeps_its_number_for_code():
    """Two pieces of one page share a row. The shorter one was taken out as a duplicate, no
    source was left for its fact, and the finished answer of the code was thrown away."""
    evidence = found("When is the museum visit in the even semester?", EXAMS)
    (short,) = evidence.hits()
    (longer,) = found("When are the end-term exams in the even semester?", EXAMS).hits()
    longer.chunk.content = f"{short.chunk.content}\nand one more line of the page"
    assert len(build_context([longer, short], budget=10**6).sources) == 1  # for the AI
    kept = build_context([longer, short], budget=10**6, keep_all=True)
    assert [s.chunk_id for s in kept.sources] == [longer.chunk.id, short.chunk.id]
