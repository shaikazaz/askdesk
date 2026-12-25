"""D95: for whom a row holds, every part of a question, day gaps, the dates of a semester and
clock times. The calendar is invented."""

import datetime as dt

import pytest

from app.services.conditions import base_name, condition_of, group_in, holds, without_group
from app.services.evidence import completed, gather
from app.services.meaning import Asked, find
from app.services.plan import told_without_time
from app.services.request import asks_clock, has_clock
from app.services.rewrite import Turn, other_semester
from app.services.short_answer import cleaned
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks
from tests.test_evidence import as_sources, paper


def row(n, name, days, weekday="Monday"):
    return f"S. No.: {n}., Details: {name}, Date: {days}, Day: {weekday}"


def event(n, name, office, days):
    return f"S. No.: {n}., Name of the Event: {name}, Department: {office}, Date: {days}"


LATE = "Last Date for the Re-registration of the Arrear Courses"
ODD = "\n".join([
    "Odd Semester - AY 2031-32",
    row(1, "Commencement of Classes", "04.08.2031"),
    row(2, LATE, "11.08.2031"),
    row(3, "Midterm Examinations", "06.10.2031 09.10.2031", "Monday Thursday"),
    row(4, "Last Day of Teaching", "24.11.2031"),
    row(5, "Window for End-Term Examinations", "08.12.2031 19.12.2031", "Monday Friday"),
])  # fmt: skip
EVEN = "\n".join([
    "Even Semester - AY 2031-32",
    row(1, "Commencement of Classes", "02.02.2032"),
    row(2, f"{LATE} (For 8th Semester B.Tech. Students)", "05.02.2032", "Thursday"),
    row(3, f"{LATE} (Except 8th Semester BTech Students)", "19.02.2032", "Thursday"),
    row(4, "Midterm Examinations", "15.03.2032 18.03.2032", "Monday Thursday"),
    row(5, "Last Day of Teaching", "17.05.2032"),
    row(6, "Window for End-Term Examinations", "24.05.2032 04.06.2032", "Monday Friday"),
])  # fmt: skip
GLASS, STONE = "Department of Glass Studies", "Department of Stone Studies"
EVENTS = "\n".join([
    "Events AY 2031-32",
    event(1, "Glass Fair", GLASS, "01.08.2031 04.08.2031"),
    event(2, "International Conference on Lamps, Lenses, and Mirrors (ICLM 2031) (Tentative)",
          GLASS, "12.11.2031 14.11.2031"),
    event(3, "International Conference on Lamps and Shades", STONE, "13.11.2031"),
    event(4, "Bottle Workshop", GLASS, "25.11.2031"),
    event(5, "Window Painting Day", GLASS, "10.12.2031"),
    event(6, "Yearly Glass Blowing Contest", GLASS, "08.03.2032"),
    event(7, "Yearly Glass Blowing Contest", GLASS, "09.09.2031"),
])  # fmt: skip
TITLE = "Academic Calendar AY 2031-32"


def documents(*texts, title=TITLE):
    return dict([paper(title, dt.date(2031, 7, 1), texts or (ODD, EVEN, EVENTS))])


def told(question, *texts):
    evidence = gather(question, documents(*texts), years={2031}, also=[question])
    if not evidence.direct:
        return None
    return completed("", evidence, as_sources(evidence.hits()))[0]


# --- for whom a row holds ----------------------------------------------------------------------

FOR, EXCEPT = f"{LATE} (For 8th Semester B.Tech. Students)", f"{LATE} (Except 8th Semester BTech)"


@pytest.mark.parametrize(
    ("who", "for_8th", "except_8th"),
    [
        ("a student in the 8th semester B.Tech programme", True, False),
        ("I am in semester 8", True, False),
        ("VIII semester B. Tech", True, False),
        ("6th semester B.Tech student", False, True),
        ("B.Tech students who are not in the 8th semester", False, True),
        ("students other than 8th semester", False, True),
        ("for the other B.Tech students", False, True),
        ("MBA students", False, True),
        ("4th year B.Tech", None, None),  # 7th or 8th semester: both rows are shown
        ("2nd year B.Tech", False, True),
        ("the last date", None, None),
    ],
)
def test_who_is_meant(who, for_8th, except_8th):
    assert holds(condition_of(FOR), group_in(who)) is for_8th
    assert holds(condition_of(EXCEPT), group_in(who)) is except_8th


def test_a_name_without_a_group_has_no_condition():
    for name in ("Winter Break for Students", "Window for Filling Feedback", "Fee for the Hostel"):
        assert condition_of(name) is None and base_name(name) == name
    assert base_name(FOR) == LATE == base_name(EXCEPT)


def test_the_group_is_not_one_more_thing_to_look_up():
    asked = "If a student is in the 8th semester B.Tech programme, what is the last date?"
    assert without_group(asked) == "what is the last date?"
    assert without_group("When does the even semester begin?") == (
        "When does the even semester begin?"
    )


@pytest.mark.parametrize(
    ("question", "has", "has_not"),
    [
        ("If a student is in the 8th semester B.Tech programme, what is the last date for arrear "
         "course re-registration?", ["05.02.2032"], ["19.02.2032", "11.08.2031"]),
        ("Last date for arrear course re-registration for a 6th semester B.Tech student?",
         ["19.02.2032"], ["05.02.2032", "11.08.2031"]),
        ("Last date for arrear course re-registration for a 5th semester B.Tech student?",
         ["11.08.2031"], ["05.02.2032", "19.02.2032"]),
        # no group named: the rule and its exception, never one of them alone
        ("What is the last date for arrear course re-registration in the even semester?",
         ["05.02.2032", "19.02.2032", "For 8th", "Except 8th"], ["11.08.2031"]),
    ],
)  # fmt: skip
def test_an_exception_stands_above_the_rule(question, has, has_not):
    text = told(question)
    assert text and all(x in text for x in has) and not any(x in text for x in has_not), text


# --- a printed name is one thing ----------------------------------------------------------------


@pytest.mark.parametrize("name", [
    "International Conference on Lamps, Lenses, and Mirrors", "ICLM 2031", "ICLM",
])  # fmt: skip
def test_a_tentative_event_is_found_and_stays_tentative(name):
    text = told(f"When is the {name}?")
    assert "12.11.2031 to 14.11.2031" in text and "Tentative" in text and GLASS in text
    assert "13.11.2031" not in text


def test_two_events_with_one_name_are_both_shown_or_the_one_of_the_semester():
    both = told("When is the Yearly Glass Blowing Contest?")
    assert "08.03.2032" in both and "09.09.2031" in both
    one = told("When is the Yearly Glass Blowing Contest in the odd semester?")
    assert "09.09.2031" in one and "08.03.2032" not in one


def test_an_unknown_event_is_not_answered_with_a_similar_one():
    assert told("When is the International Conference on Lamps and Doors?") is None
    assert told("When is the ICLM 2035?") is None


@pytest.mark.parametrize(("year", "found"), [("2031", True), ("2033", False)])
async def test_an_event_of_another_year_is_no_answer(year, found):
    question = f"When is the lamp conference {year}?"
    asked = Asked(kind="facts", things=["Conference on Lamps and Lenses"])
    plan = (await find(asked, question, documents(EVENTS), OneVector())).plan
    assert bool(plan and plan.facts) is found


# --- every part -------------------------------------------------------------------------------


def test_the_start_of_a_semester_is_a_part_of_its_own():
    text = told("When does the even semester begin, and when does its end-term exam window start?")
    assert "02.02.2032" in text and "24.05.2032" in text and "04.08.2031" not in text


def test_a_part_without_an_answer_is_named_and_the_other_one_is_kept():
    question = "When does the even semester begin and what is the locker fee?"
    plan = gather(question, documents(), years={2031}, also=[question]).plan
    assert [f.rows[0].days[0] for f in plan.facts] == [dt.date(2032, 2, 2)]
    assert "locker fee" in plan.missing[0] and not plan.complete


# --- days between -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "has"),
    [
        ("How many days after the last day of teaching does the even semester end-term exam window "
         "begin?", "7 days from 17.05.2032"),
        ("How many days before the even semester end-term exams is the last day of teaching?",
         "7 days from 17.05.2032"),
        ("How many days separate the commencement of odd semester classes and the last day of "
         "teaching?", "112 days from 04.08.2031"),
        ("How many days are there from the commencement of odd semester classes to the last day of "
         "teaching, counting both days?", "113 calendar days from 04.08.2031"),
        ("How many days are between the last day of teaching of the odd semester and the start of "
         "even semester classes?", "70 days from 24.11.2031"),
        ("How many days after the end-term exams is the last day of teaching in the even semester?",
         "before"),
    ],
)  # fmt: skip
def test_days_are_counted_by_code(question, has):
    assert has in (told(question) or "nothing"), told(question)


def test_no_number_is_made_up_when_a_date_is_missing():
    assert told("How many days after the garden party do the even semester exams start?") is None


class OneVector:
    """Every name means the same: what is found depends on the words alone."""

    async def embed(self, texts):
        return [[1.0, 0.0] for _ in texts]


async def test_the_length_of_the_exams_is_no_answer_to_how_many_days_after():
    question = "How many days after the garden party does the even semester exam window begin?"
    asked = Asked(kind="facts", things=["end-term examinations"])
    plan = (await find(asked, question, documents(EVEN), OneVector())).plan
    assert not plan.complete and "the number of days" in plan.missing


# --- during the odd semester --------------------------------------------------------------------


def test_events_of_a_semester_are_chosen_by_its_dates():
    text = told(f"List all events of the {GLASS} during the odd semester.")
    # the fair ends on the first day of classes, so one of its days is inside
    assert all(x in text for x in ("01.08.2031", "12.11.2031", "09.09.2031")), text
    assert not any(x in text for x in ("25.11.2031", "10.12.2031", "08.03.2032", STONE)), text
    assert "lists 3" in text and "04.08.2031" in text and "24.11.2031" in text
    assert "3 more entries are outside these dates" in text


def test_the_wider_period_when_it_is_asked_for():
    text = told(f"List all events of the {GLASS} in the odd semester including the exam period.")
    assert "25.11.2031" in text and "10.12.2031" in text and "08.03.2032" not in text
    year = told(f"List all events of the {GLASS} in the academic year.")
    assert "08.03.2032" in year and "lists 6" in year


def test_without_the_dates_of_the_semester_code_does_not_answer():
    assert told(f"List all events of the {GLASS} during the odd semester.", EVENTS) is None


# --- a time of day ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "clock"),
    [
        ("What is the exact timing of the exams?", True),
        ("At what time do the exams start?", True),
        ("How many hours is the exam?", True), ("When do the exams start?", False),
        ("How many times can I apply?", False), ("Show the exam timetable", False),
    ],
)  # fmt: skip
def test_a_question_for_the_time(text, clock):
    assert asks_clock(text) is clock


@pytest.mark.parametrize(
    ("text", "clock"),
    [
        ("Session: 9.30 am", True), ("09:30 to 12:30", True), ("10.00 - 13.00", True),
        ("05.10.2026 08.10.2026", False), ("CGPA of 8.00", False), ("Total: 96", False),
    ],
)  # fmt: skip
def test_a_date_is_no_time(text, clock):
    assert has_clock(text) is clock


def test_dates_do_not_answer_what_time():
    question = "What is the exact timing of the midterm examinations?"
    pieces = documents()
    plan = gather(question, pieces, years={2031}, also=[question]).plan
    assert not plan.complete and plan.missing == ["the time of day"]
    said = told_without_time(plan, pieces)
    assert said.complete and said.partial and "not the time of day" in said.lead
    # some text has a clock time: it may be the one asked for, so code does not say "no time"
    timed = documents(ODD, EVEN, "All examinations: 09:30 to 12:30")
    plan = gather(question, timed, years={2031}, also=[question]).plan
    assert told_without_time(plan, timed) is None


# --- citations and follow-ups -------------------------------------------------------------------


def test_two_sources_in_one_marker_are_two_markers():
    sources = as_sources([
        h for hits in documents().values() for h in hits
    ])  # fmt: skip
    text = cleaned("The classes start on 04.08.2031 [S1,S2].", "When do classes start?", sources)
    assert "[S1][S2]" in text


def test_the_same_question_for_the_other_semester():
    before = [
        Turn("user", "When do midterm exams start in the odd semester?"),
        Turn("assistant", "x"),
    ]
    assert other_semester("and in the even semester?", before) == (
        "When do midterm exams start in the even semester?"
    )
    plain = [Turn("user", "When do midterm exams start?")]
    assert other_semester("what about even?", plain) == (
        "When do midterm exams start for the even semester?"
    )
    assert other_semester("when do even semester classes start?", before) is None
    assert other_semester("and in the even semester?", []) is None


# --- through the API ----------------------------------------------------------------------------


@pytest.fixture
async def reader(db_client, db_session, settings):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(
        db_session, workspace, [ODD, EVEN, EVENTS], title="Academic Calendar"
    )
    await log_in(db_client, db_session, settings, await make_active_user(db_session, workspace))


async def test_exam_timings_through_the_api(app, db_client, reader):
    llm = use_llm(app, "NOT_FOUND")
    done = last((await ask(db_client, "What is the exact timing of the midterm examinations?"))[1])
    assert done["answer_type"] == "answer" and done["status"] == "PARTIAL" and done["partial"]
    assert "not the time of day" in done["content"] and done["citations"] and llm.calls == []


async def test_a_follow_up_for_the_other_semester_through_the_api(app, db_client, reader):
    use_llm(app, "NOT_FOUND")
    _, first = await ask(db_client, "When do midterm examinations start in the odd semester?")
    done = last(first)
    assert "06.10.2031" in done["content"]
    talk = next(d["conversation_id"] for _, d in first if d.get("conversation_id"))
    _, second = await ask(db_client, "and in the even semester?", conversation_id=talk)
    assert "15.03.2032" in last(second)["content"] and "06.10.2031" not in last(second)["content"]
