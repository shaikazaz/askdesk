"""D80: day counts worked out by code. The dates are made up on the pattern of real circulars."""

import datetime as dt

import pytest

from app.services.durations import (
    asks_for_days,
    checked_day_counts,
    dates_in,
    days_without,
    duration_notes,
    ranges_in,
    with_calendar_days,
    wrong_day_counts,
)

SCHEDULE = (
    "S. No.: 1., Programme: First Semester (Regular), From: 04.01.2027 (Monday), "
    "To: 19.01.2027 (Tuesday)\n"
    "S. No.: 7., Programme: Arrear Examinations, From: 20.01.2027 (Wednesday), "
    "To: 23.01.2027 (Saturday)\n"
    "2. No examinations will be held on Sundays or on 14 , 15 and 16 January 2027 (Pongal)."
)


@pytest.mark.parametrize(
    "unit",
    [
        "Regular exams run from 4 January 2027 to 19 January 2027, a total of 16 days",
        "Regular exams: 04.01.2027 \u2013 19.01.2027, 16 days.",
        "Regular exams run 4\u201319 January 2027 (16 calendar days, both days counted)",
        "The 16-day regular window runs from 4 to 19 January 2027",
        "- Regular: 4 January to 19 January 2027. Total days: 16",
        "Regular exams run from January 4 to January 19, 2027 (16 days)",
        "Regular exams run from 4 to 19 January (16 days)",  # the year comes from the source
    ],
)
def test_right_count_is_accepted(unit):
    assert checked_day_counts(unit, [SCHEDULE]) == {16}
    assert wrong_day_counts(unit, [SCHEDULE]) == set()


@pytest.mark.parametrize("n", [15, 17, 12])
def test_wrong_count_is_not(n):
    unit = f"Regular exams run from 4 January 2027 to 19 January 2027, a total of {n} days"
    assert checked_day_counts(unit, [SCHEDULE]) == set()
    assert wrong_day_counts(unit, [SCHEDULE]) == {n}


def test_two_ranges_keep_their_own_counts():
    unit = (
        "Regular exams are 4 to 19 January 2027 (16 days) while arrears are "
        "20 to 23 January 2027 (4 days)"
    )
    assert checked_day_counts(unit, [SCHEDULE]) == {16, 4}
    swapped = (
        unit.replace("16 days", "x days").replace("4 days", "16 days").replace("x days", "4 days")
    )
    assert checked_day_counts(swapped, [SCHEDULE]) == set()
    assert wrong_day_counts(swapped, [SCHEDULE]) == {4, 16}


def test_whole_period_from_two_rows():
    unit = "Together the exams run from 4 January 2027 to 23 January 2027, 20 days"
    assert checked_day_counts(unit, [SCHEDULE]) == {20}


def test_exam_days_leave_out_the_days_the_source_names():
    assert days_without(dt.date(2027, 1, 4), dt.date(2027, 1, 19), SCHEDULE) == 11
    unit = "Regular exams are held on 11 exam days between 4 January 2027 and 19 January 2027"
    assert checked_day_counts(unit, [SCHEDULE]) == {11}
    # without the source's own rule there is nothing to leave out
    rows = SCHEDULE.split("2. No")[0]
    assert checked_day_counts(unit, [rows]) == set()


def test_dates_must_be_in_the_cited_source():
    unit = "Regular exams run from 5 January 2027 to 19 January 2027, 15 days"
    assert checked_day_counts(unit, [SCHEDULE]) == set()


def test_a_printed_day_count_is_not_called_wrong():
    source = SCHEDULE + "\nApply for revaluation within 7 days of the results."
    unit = "After the exams of 4 to 19 January 2027 you can apply within 7 days"
    assert wrong_day_counts(unit, [source]) == set()


def test_dates_and_ranges():
    assert [d for _, _, d in dates_in("from 7 December 2026 to 3 January 2027")] == [
        dt.date(2026, 12, 7),
        dt.date(2027, 1, 3),
    ]
    assert dates_in("page 4 of 19, room 12") == []
    row = "Mid-Term, Earlier Date: 01.03.2027 04.03.2027, Revised Date: 15.03.2027 18.03.2027"
    assert [(r.start.day, r.end.day) for r in ranges_in(row)] == [(1, 4), (15, 18)]
    assert ranges_in("Results on 8 February 2027") == []


def test_notes_only_when_days_are_asked():
    assert asks_for_days("total no of exam day in circular 14")
    assert asks_for_days("How long is the winter break?")
    assert not asks_for_days("When do the exams start?")
    assert duration_notes("When do the exams start?", [(1, SCHEDULE)]) == []
    notes = duration_notes("How many days do the arrear examinations run?", [(1, SCHEDULE)])
    assert notes[0].startswith('[S1] 20.01.2027 to 23.01.2027: write "4 calendar days')
    assert any("16 calendar days (11 exam days" in n for n in notes)


def test_exam_days_are_not_counted_for_a_registration_window():
    text = (
        "Regular exams: 04.01.2027 to 19.01.2027\n"
        "Window for exam registration: 11.01.2027 to 18.01.2027\n"
        "No examinations will be held on Sundays."
    )
    notes = "\n".join(duration_notes("how many days is the window?", [(1, text)]))
    assert '04.01.2027 to 19.01.2027: write both counts "16 calendar days (14 exam days' in notes
    assert '11.01.2027 to 18.01.2027: write "8 calendar days"' in notes


@pytest.mark.parametrize(
    "unit",
    [
        "- Circular 15 (11 Dec 2026): mid-term on 15 Mar 2027 and 18 Mar 2027, 4 calendar days",
        "- Circular 15 dated 11 Dec 2026: mid-term 15 Mar 2027 to 18 Mar 2027, 4 days",
    ],
)
def test_the_documents_own_date_starts_no_range(unit):
    source = ["Circular 15, 11.12.2026\nMid-Term Examinations: 15.03.2027 18.03.2027"]
    assert checked_day_counts(unit, source) == {4}
    assert wrong_day_counts(unit, source) == set()
    assert wrong_day_counts(unit.replace("4 ", "5 "), source) == {5}


def test_a_start_date_of_and_an_end_date_of_is_a_range():
    unit = "It has a start date of 4 January 2027 and an end date of 19 January 2027: 16 days"
    assert checked_day_counts(unit, ["04.01.2027 to 19.01.2027"]) == {16}


def test_the_whole_count_is_added_to_exam_days_alone():
    """The owner's first question on gpt-oss-20b: right dates, "11 exam days", no 16."""
    text = (
        "- First semester: 04.01.2027 \u2013 19.01.2027, **11 exam days** [S1]\n"
        "- Arrears: 20.01.2027 \u2013 23.01.2027, 4 exam days [S1]"
    )
    assert with_calendar_days(text, [SCHEDULE]) == text.replace(
        "**11 exam days**", "**16 calendar days, 11 exam days**"
    )
    for same in (
        "04.01.2027 to 19.01.2027, 16 calendar days (11 exam days) [S1]",
        "11 exam days [S1]",  # no dates next to it
        "05.02.2030 to 19.02.2030, 11 exam days [S1]",  # dates of no source
        "Apply 3 days before 19.01.2027 [S1]",
    ):
        assert with_calendar_days(same, [SCHEDULE]) == same
