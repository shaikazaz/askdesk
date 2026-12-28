"""D103: code chooses the table rows a question asks for (rag/context/row_filter.py).
All documents here are invented."""

import datetime as dt
import uuid

import pytest

from app.services.rag.context.row_filter import (
    Record,
    asks_for_all,
    cells_of,
    choose_rows,
    days_asked,
    months_asked,
)

COLUMNS = ("No.", "Event", "Department", "Date", "Day")
EVENTS = [
    ("1", "Robot Fair", "Department of Physics", "02.03.2031 to 04.03.2031", "-"),
    ("2", "Poster Day", "Department of Botany", "05.03.2031", "Wednesday"),
    ("3", "Guest Talk", "Department of Physics", "10.03.2031", "Monday"),
    ("4", "Reading Month", "Department of History", "01.03.2031 to 31.03.2031", "-"),
    ("5", "Music Night (Provisional)", "Department of History", "12.04.2031", "Saturday"),
    ("6", "Alumni Walk", "Department of Botany", "May 2031 (Provisional)", "-"),
    ("7", "Chess Cup", "Department of Physics", "31.04.2031", "-"),
]


def table(title="Events 2030-31", columns=COLUMNS, rows=EVENTS) -> list[Record]:
    return [Record(uuid.uuid4(), 3, title, tuple(columns), tuple(r)) for r in rows]


HOLIDAYS = table("Holidays", ("No.", "Occasion", "Date"), [("1", "Spring Day", "04.03.2031")])
BOARD = table(
    "Board Meetings (Provisional)", ("No.", "Meeting", "Date"),
    [("1", "First Board Meeting", "06.03.2031"), ("2", "Second Board Meeting", "07.05.2031")],
)  # fmt: skip


def names(rows) -> list[str]:
    return [r.name for r in rows]


@pytest.mark.parametrize(
    ("question", "first", "last"),
    [
        ("events between 3 March and 10 March 2031", (2031, 3, 3), (2031, 3, 10)),
        ("events from 3 to 10 March 2031", (2031, 3, 3), (2031, 3, 10)),
        ("events 03.03.2031 to 10.03.2031", (2031, 3, 3), (2031, 3, 10)),
        ("events from March 3 to March 10, 2031", (2031, 3, 3), (2031, 3, 10)),
        ("from 28 December to 3 January 2031", (2030, 12, 28), (2031, 1, 3)),
    ],
)
def test_the_days_a_question_names(question, first, last):
    assert days_asked(question) == [(dt.date(*first), dt.date(*last))]


def test_two_days_are_no_period():
    assert days_asked("exams on 3 and 10 March 2031") == []
    assert days_asked("events between 31 and 40 March 2031") == []


def test_months_take_the_year_of_the_question_or_of_the_table():
    march = (dt.date(2031, 3, 1), dt.date(2031, 3, 31))
    assert months_asked("events in March 2031", {2030, 2031}) == [march]
    assert months_asked("events in March, AY 2030-31", {2031}) == [march]
    assert months_asked("November to February 2031") == [
        (dt.date(2030, 11, 1), dt.date(2031, 2, 28))
    ]
    until = "from August to December 2031, also when they continue into January 2032"
    assert months_asked(until) == [(dt.date(2031, 8, 1), dt.date(2031, 12, 31))]
    assert len(months_asked("What runs into January 2032?")) == 1
    assert months_asked("Students may apply in 2031", {2031}) == []


def test_an_empty_cell_does_not_hide_a_row():
    line = "Event: Alumni Walk, Date: May 2031 (Provisional)"
    assert cells_of(line, ["Event", "Date", "Day"]) == [
        "Alumni Walk",
        "May 2031 (Provisional)",
        "-",
    ]
    assert cells_of("The walk is in May.", ["Event", "Date", "Day"]) is None


def test_every_event_between_two_days():
    chosen = choose_rows("Which events are between 3 and 10 March 2031?", table() + HOLIDAYS)
    # not the holiday: the question says "events", and that is the other table
    assert names(chosen.fits) == ["Robot Fair", "Poster Day", "Guest Talk", "Reading Month"]
    assert names(chosen.around) == ["Robot Fair", "Reading Month"]  # started earlier
    assert chosen.is_list


def test_a_department_and_a_month():
    chosen = choose_rows("List all Department of Physics events in March 2031", table())
    assert names(chosen.fits) == ["Robot Fair", "Guest Talk"]
    assert len(chosen.left_out) == len(EVENTS) - 2


def test_a_department_without_a_row_in_that_month_keeps_its_other_rows():
    chosen = choose_rows("List all Department of Botany events in April 2031", table())
    assert chosen.fits == [] and not chosen.is_list
    assert len(chosen.wanted) == 2


def test_a_day_that_does_not_exist_still_belongs_to_its_month():
    chosen = choose_rows("List all Department of Physics events in April 2031", table())
    assert names(chosen.fits) == ["Chess Cup"]


def test_a_label_in_a_name_a_date_or_the_title_of_a_table():
    chosen = choose_rows("Find all provisional entries", table() + BOARD)
    assert names(chosen.fits)[:2] == ["Music Night (Provisional)", "Alumni Walk"]
    assert names(chosen.fits)[2:] == ["First Board Meeting", "Second Board Meeting"]
    assert chosen.whole_tables == ["Board Meetings (Provisional)"]
    # the question names no label: nothing is chosen
    assert not choose_rows("Find all entries", table() + BOARD).fits


def test_one_more_condition_is_left_to_the_ai():
    """ "Fair" stands in one of the rows only: code can't say which rows are the answer."""
    chosen = choose_rows("List every Department of Physics fair", table())
    assert chosen.fits and not chosen.is_list


def test_a_question_about_one_thing_is_no_list():
    assert not asks_for_all("When is the Robot Fair?")
    assert not asks_for_all("What comes after the Robot Fair?")
    assert asks_for_all("Which events are in March?") and asks_for_all("What are the deadlines?")
    chosen = choose_rows("When is the Department of Physics Robot Fair?", table())
    assert not chosen.is_list


def test_a_longer_name_is_one_thing_and_not_a_group():
    rows = [("1", "Winter School", "01.03.2031"), ("2", "Winter School", "01.04.2031"),
            ("3", "Winter School on Robots (Provisional)", "01.05.2031")]  # fmt: skip
    records = table("Events", ("No.", "Event", "Date"), rows)
    assert not choose_rows("When is the Winter School on Robots?", records).left_out
    assert len(choose_rows("List every Winter School", records).fits) == 2


def test_a_quoted_word_is_looked_for_in_the_names_first():
    rows = [("1", "Research Day", "Office of Sports"), ("2", "Sports Day", "Office of Research"),
            ("3", "Open Day", "Office of Research")]  # fmt: skip
    records = table("Events", ("No.", "Event", "Office"), rows)
    assert names(choose_rows('Find every event with "Research"', records).fits) == ["Research Day"]
    assert len(choose_rows('Find every event of the "Office of Research"', records).fits) == 2
