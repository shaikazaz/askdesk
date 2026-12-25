"""D96: exact days as a limit ("from 3 August to 30 November"), complete lists, and dates worked
out by code. The calendar is invented; test_calendar_regression.py asks the real one."""

import datetime as dt

import pytest

from app.evals.dataset import EvalRow, Expect
from app.evals.grading import cited_right, entries_in, grade_answer, has_any
from app.providers.fakes import FakeEmbedder
from app.services.conditions import group_in
from app.services.evidence import (
    NOT_SURE_ALL,
    gather,
    months_asked,
    names_another_office,
    unsure_list,
    without_foreign_rows,
)
from app.services.grounding import named_missing
from app.services.meaning import Asked, find
from app.services.plan import told_without_time
from app.services.window import dates_left, days_named, window_in, without_window
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks
from tests.test_conditions_and_parts import (
    EVEN,
    EVENTS,
    GLASS,
    ODD,
    STONE,
    TITLE,
    documents,
    event,
    told,
)

D = dt.date
AUG_NOV = (D(2031, 8, 3), D(2031, 11, 30))


# --- the window --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "from 3 August to 30 November 2031",
        "(3 August to 30 November 2031)",
        "between 3rd August and 30th November 2031",
        "from 03.08.2031 to 30.11.2031",
        "2031-08-03 to 2031-11-30",
        "Aug 3 - Nov 30, 2031",
        "3 Aug 2031 \u2013 30 Nov 2031",
        "from 3 August until 30 November",  # the year of the academic year asked about
    ],
)
def test_a_range_of_days(text):
    found = window_in(f"all events {text}?", {2031})
    assert (found.start, found.end) == AUG_NOV
    assert not dates_left(without_window(f"all events {text}?", [found]))


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("from 15 to 20 August 2031", D(2031, 8, 15), D(2031, 8, 20)),
        ("15-20 August 2031", D(2031, 8, 15), D(2031, 8, 20)),
        ("from 20 December to 5 January 2032", D(2031, 12, 20), D(2032, 1, 5)),
        ("from 20 December 2031 to 5 January", D(2031, 12, 20), D(2032, 1, 5)),
        ("before 1 October 2031", D.min, D(2031, 9, 30)),
        ("until 1 October 2031", D.min, D(2031, 10, 1)),
        ("after 1 March 2032", D(2032, 3, 2), D.max),
        ("since 1 March 2032", D(2032, 3, 1), D.max),
        ("after 1 March 2032 and before 10 March 2032", D(2032, 3, 2), D(2032, 3, 9)),
    ],
)
def test_other_ranges(text, start, end):
    found = window_in(f"list the events {text}", {2031})
    assert (found.start, found.end) == (start, end)


@pytest.mark.parametrize(
    "text",
    [
        "from August to November 2031",  # whole months: months_asked
        "on 3 August and 30 November 2031",  # two days, no range
        "from 30.11.2031 to 03.08.2031",  # backwards
        "from 3 to 31 November 2031",  # no such day
        "in August 2031",
        "from page 3 to 5",
    ],
)
def test_no_range_of_days(text):
    assert window_in(text, {2031}) is None


def test_an_unknown_year_is_no_window_and_stays_visible():
    text = "events from 3 August to 30 November"
    assert window_in(text, None) is None and dates_left(text)
    assert [d.start for d in days_named("on 3 August and 30 November 2031", {2031})] == [*AUG_NOV]


def test_months_still_work():
    assert months_asked("from August to November 2031", {2031}) == [
        (D(2031, 8, 1), D(2031, 11, 30))
    ]
    assert months_asked("from 3 August to 30 November 2031", {2031}) == [AUG_NOV]


def test_march_is_a_month_and_no_degree():
    assert not group_in("the events for March 2032") and group_in("for M.Arch students")


# --- complete lists ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "when",
    [
        "from 3 August to 30 November 2031",
        "during the odd-semester teaching period (3 August to 30 November 2031)",
        "between 03.08.2031 and 30.11.2031",
    ],
)
def test_all_events_of_a_department_in_exact_days(when):
    text = told(f"List all events organized by the {GLASS} {when}.")
    assert "lists 4 from 03.08.2031 to 30.11.2031 (at least one day inside)" in text
    names = ("Glass Fair", "ICLM 2031", "Bottle Workshop", "09.09.2031")
    assert all(x in text for x in names)
    assert "Window Painting" not in text and "08.03.2032" not in text and STONE not in text


def test_an_event_partly_outside_counts_and_one_day_before_does_not():
    assert "Glass Fair" in told(f"List all events of the {GLASS} from 4 August to 9 August 2031")
    assert told(f"List all events of the {GLASS} from 5 August to 9 August 2031") is None


def test_open_ends_and_one_day():
    text = told(f"List the {GLASS} events after 1 December 2031")
    assert "lists 2" in text and "10.12.2031" in text and "08.03.2032" in text
    text = told(f"Show all {GLASS} events before 1 October 2031")
    assert "lists 2" in text and "09.09.2031" in text
    text = told(f"Which events does the {GLASS} have on 13 November 2031?")
    assert "lists 1" in text and "ICLM" in text


def test_days_that_were_not_understood_are_never_ignored():
    # no academic year is known: code must not call the whole list complete
    evidence = gather(
        f"List all events of the {GLASS} from 3 August to 30 November", documents(), years=None
    )
    assert not (evidence.rows and evidence.rows.complete)


def test_a_long_list_is_not_cut():
    many = "\n".join(
        ["Events AY 2031-32"]
        + [event(i, f"Glass Talk {chr(65 + i % 26)}{i}", GLASS, f"{i % 27 + 1:02}.09.2031")
           for i in range(1, 91)]
    )  # fmt: skip
    text = told(f"List every event of the {GLASS} in the academic year", ODD, EVEN, many)
    assert "lists 90" in text and text.count("\n- ") == 90


def test_initials_and_names_of_one_word():
    rows = "\n".join([
        "Events AY 2031-32",
        event(1, "Lamp Expo", "Department of Glass and Sand Studies", "03.09.2031"),
        event(2, "Sand Day", "XQTI", "04.09.2031"),
        event(3, "Rock Day", STONE, "05.09.2031"),
    ])  # fmt: skip
    text = told("List all GSS events in September 2031", ODD, rows)
    assert "Lamp Expo" in text and "Sand Day" not in text
    text = told("Which events are organised by XQTI?", ODD, rows)
    assert "Sand Day" in text and "Lamp" not in text


def test_everything_in_some_days_and_status():
    text = told("What events happen from 10 to 14 November 2031?")
    assert "2 entries" in text and "ICLM" in text and "Lamps and Shades" in text
    text = told("Which events are tentative?")
    assert "marks 1 entry as tentative" in text and "ICLM" in text
    assert told("Which events are cancelled?") is None  # no row says so


def test_all_dates_of_one_name():
    text = told("Give all the dates of the Yearly Glass Blowing Contest")
    assert "2 times" in text and "09.09.2031" in text and "08.03.2032" in text


# --- worked out by code ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "has"),
    [
        ("How many elapsed calendar days separate the commencement of odd-semester classes and the "
         "last day of teaching?", ["112 days", "113 when both"]),
        ("What is the inclusive number of calendar days from the commencement of odd semester "
         "classes to the last day of teaching?", ["113 calendar days", "112 days apart"]),
        ("How many days are there from the commencement of odd semester classes to the last day of "
         "teaching, excluding both days?", ["111 days in between"]),
        ("How many weeks are there from the commencement of odd semester classes to the last day "
         "of teaching?", ["16 weeks from", "(112 days)"]),
        ("How many calendar days are there from 4 August 2031 to 24 November 2031?", ["112 days"]),
        ("Which date is 10 days after the last day of teaching in the odd semester?",
         ["04.12.2031, Thursday", "24.11.2031"]),
        ("What is the date two weeks before the even semester end-term examinations begin?",
         ["10.05.2032", "14 days before"]),
        ("Compare the teaching periods of the odd and even semesters. Which one is longer?",
         ["112 days apart", "105 days apart", "odd semester has the longer", "by 7 days"]),
        ("Which comes first in the odd semester: the last day of teaching or the midterm "
         "examinations?", ["First: Midterm Examinations, 49 days before"]),
        ("Is the Bottle Workshop held during the odd semester teaching period?",
         ["No. It is after the odd semester", "25.11.2031"]),
        ("Does the Glass Fair overlap the odd semester teaching period?", ["Partly", "01.08.2031"]),
        ("Does the International Conference on Lamps and Shades fall within the odd semester?",
         ["Yes. It is inside", "13.11.2031"]),
        ("Does the Bottle Workshop fall between 20 November and 30 November 2031?", ["Yes"]),
    ],
)  # fmt: skip
def test_worked_out(question, has):
    text = told(question)
    assert text and all(x in text for x in has), text


@pytest.mark.parametrize(
    "question",
    [
        "Which date is 10 days after the glass exam results?",  # no such row
        "How many working days are there from 4 August 2031 to 24 November 2031?",
        "How many days are there from 5 August 2031 to 6 August 2031?",  # nothing prints them
        "Is the Moon Festival held during the odd semester teaching period?",
        "Why is the Bottle Workshop held during the odd semester?",
        "Which comes first: the moon festival or the midterm examinations?",
        "What is the venue of the Bottle Workshop?",
        "When must I pay if I apply 10 days after the last day of teaching?",
    ],
)
def test_left_to_the_ai(question):
    assert told(question) is None


def test_the_sum_of_two_months():
    table = "\n".join([
        "Working Days for the Even Semester - AY 2031-32",
        "Month: Total Days, February-32: 19, March-32: 21, April-32: 18, May-32: 12, "
        "Total Working Days: 70",
    ])  # fmt: skip
    text = told("What is the combined number of working days for March and April 2032?", table)
    assert "21 + 18 = 39" in text


# --- what an AI wrote --------------------------------------------------------------------------


def unsure(question):
    evidence = gather(question, documents(), years={2031})
    assert evidence.rows and not evidence.rows.complete
    return evidence


def test_rows_of_another_department_are_removed_from_an_ai_answer():
    question = f"List all well attended events of the {GLASS} from 3 August to 30 November 2031"
    evidence = unsure(question)
    good, stone, late = (
        "- Bottle Workshop: 25.11.2031 [S1]",
        "- International Conference on Lamps and Shades: 13.11.2031 [S1]",
        "- Window Painting Day: 10.12.2031 [S1]",
    )
    text, out = without_foreign_rows("\n".join([good, stone, late]), question, evidence, {2031})
    assert text == good and out == [stone, late]
    assert without_foreign_rows(good, question, evidence, {2031}) == (good, [])


def test_an_ai_list_does_not_claim_to_be_complete():
    question = f"List all well attended events of the {GLASS} in 2031-32"
    evidence = unsure(question)
    two = "- Glass Fair: 01.08.2031 [S1]\n- Bottle Workshop: 25.11.2031 [S1]"
    assert unsure_list(two, question, evidence)
    assert not unsure_list("The Glass Fair is on 01.08.2031 [S1].", question, evidence)


async def test_the_guard_through_ask(app, db_client, db_session, settings):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(
        db_session, workspace, [ODD, EVEN, EVENTS], title=TITLE, status="published"
    )
    await log_in(db_client, db_session, settings, await make_active_user(db_session, workspace))
    use_llm(
        app,
        '{"kind": "other"}',
        "- Bottle Workshop: 25.11.2031 [S1]\n- Glass Fair: 01.08.2031 to 04.08.2031 [S1]\n"
        "- International Conference on Lamps and Shades: 13.11.2031 [S1]",
    )
    question = f"List all well attended events of the {GLASS} from 3 August to 30 November 2031"
    done = last((await ask(db_client, question))[1])
    assert "Lamps and Shades" not in done["content"]
    if done["answer_type"] == "answer":
        assert "Bottle Workshop" in done["content"] and NOT_SURE_ALL in done["content"]
        assert done["status"] == "PARTIAL"


@pytest.mark.parametrize(
    ("question", "missing"),
    [
        ("When and in what hall is the Bottle Workshop?", None),
        ("What is the venue of the Bottle Workshop?", "the venue"),
        ("How much is the fee for the Bottle Workshop?", "the fee"),
    ],
)
async def test_the_date_is_no_answer_to_another_question(question, missing):
    pieces = documents()
    asked = Asked(kind="facts", things=["Bottle Workshop"])
    plan = (await find(asked, question, pieces, FakeEmbedder())).plan
    if missing:
        assert plan.missing == [missing] and not plan.complete
        said = told_without_time(plan, pieces)
        assert f"gives the date, but not {missing}" in said.lead and said.partial
        venue = documents(ODD, EVEN, EVENTS, "The fee for guests in this hall is INR 200.")
        assert told_without_time(plan, venue) is None  # a text may have it: the AI reads it


async def test_a_part_the_ai_did_not_name_is_not_forgotten():
    question = "When is the Bottle Workshop, and what is the library fine per day?"
    asked = Asked(kind="facts", things=["Bottle Workshop"])
    plan = (await find(asked, question, documents(), FakeEmbedder())).plan
    assert plan.missing == ["library fine per day"] and plan.facts
    question = "When is the Bottle Workshop, and when is the Glass Fair?"
    asked = Asked(kind="facts", things=["Bottle Workshop", "Glass Fair"])
    assert (await find(asked, question, documents(), FakeEmbedder())).plan.complete


def test_another_office_is_no_answer_about_this_one():
    question = f"Who is the head of the {GLASS}?"
    assert names_another_office(f"{STONE} [S2]", question, documents())
    assert not names_another_office(f"Prof. Lamp leads the {GLASS} [S2]", question, documents())
    assert not names_another_office("Prof. Lamp [S2]", question, documents())
    assert not names_another_office(f"{STONE} [S2]", "Who runs the Rock Day?", documents())


def test_what_the_ai_called_missing_is_kept():
    text = "It ends on 24 November 2031. Not in the documents: library fine per day (odd) [S1][S2]"
    assert named_missing(text) == ["library fine per day (odd)"]
    assert named_missing("It ends on 24 November 2031 [S1].") == []


@pytest.mark.parametrize(
    ("text", "right"),
    [("30 November 2031", True), ("30th Nov, 2031", True), ("30 November 2032", False),
     ("29.11.2031", False), ("30 days", False)],
)  # fmt: skip
def test_a_day_is_the_same_day_in_any_writing(text, right):
    assert has_any(f"It is on {text}.", "30.11.2031") is right


# --- how it is measured ------------------------------------------------------------------------


def test_a_list_with_one_entry_too_many_is_wrong():
    row = EvalRow("x", "list", "?", (Expect("Cal", 3),), ("A",), entries=2)
    cited = [{"title": "Cal", "page": 3}, {"title": "Cal", "page": 9}]
    assert grade_answer(row, "answer", "- A\n- B", cited)[0]
    assert not grade_answer(row, "answer", "- A\n- B\n- C", cited)[0]
    assert cited_right(row, cited) == 0.5
    assert entries_in("- A\n**Dates that were counted**\n- x") == 1 and entries_in("A.") is None


def test_the_sources_of_a_worked_out_date_are_both_rows():
    evidence = gather(
        "Does the Bottle Workshop overlap the odd semester teaching period?",
        documents(), years={2031},
    )  # fmt: skip
    (fact,) = evidence.plan.facts
    assert [r.name for r in fact.rows] == [
        "Bottle Workshop", "Commencement of Classes", "Last Day of Teaching",
    ]  # fmt: skip
