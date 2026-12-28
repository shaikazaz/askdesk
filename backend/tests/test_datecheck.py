"""Date check (DECISIONS D14): a weekday printed in a source that doesn't match the calendar.

The real case: List of Holidays 2027 prints "DEEPAVALI 29-09-2027 FRIDAY"; 29-09-2027 is a
Wednesday. The answer keeps the document's date and adds one note."""

import datetime as dt

import pytest

from app.services.rag.grounding.datecheck import (
    date_warnings,
    find_dates,
    printed_weekdays,
    with_right_weekdays,
)
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

DEEPAVALI_ROW = "17. | DEEPAVALI 29-09-2027 | FRIDAY"
WARNING = (
    "Note: the document lists this date as Friday, but 29-09-2027 is a Wednesday. "
    "Please confirm with the office."
)


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("on 29-09-2027 ", dt.date(2027, 9, 29)),
        ("on 29.09.2027", dt.date(2027, 9, 29)),
        ("on 29/09/27", dt.date(2027, 9, 29)),
        ("on 2027-09-29", dt.date(2027, 9, 29)),
        ("on 29 September 2027", dt.date(2027, 9, 29)),
        ("on 29th Sep, 2027", dt.date(2027, 9, 29)),
        ("on 02nd December 2026", dt.date(2026, 12, 2)),
        ("on September 29, 2027", dt.date(2027, 9, 29)),
        ("on Sept. 29th 2027", dt.date(2027, 9, 29)),
    ],
)
def test_finds_dates_in_common_formats(text, day):
    assert [f.day for f in find_dates(text)] == [day]


@pytest.mark.parametrize(
    "text",
    ["29 September", "Rs. 25,000", "1.2) CGPA 8.00", "31-02-2027", "29-O9-2027", "11.00 AM"],
)
def test_no_date_without_a_real_full_date(text):
    assert find_dates(text) == []


def test_a_wrong_printed_weekday_gives_one_note():
    answer = "Deepavali 2027 is on 29-09-2027 (Friday) [S1]."
    assert date_warnings(answer, [DEEPAVALI_ROW]) == [WARNING]


def test_the_note_names_the_date_as_the_answer_wrote_it():
    notes = date_warnings("It is on 29 September 2027 [S1].", [DEEPAVALI_ROW])
    assert notes == [
        "Note: the document lists this date as Friday, but 29 September 2027 is a "
        "Wednesday. Please confirm with the office."
    ]


def test_a_date_repeated_in_the_answer_gets_one_note():
    answer = "29-09-2027 [S1]. Again: 29.09.2027 [S1]."
    assert len(date_warnings(answer, [DEEPAVALI_ROW, DEEPAVALI_ROW])) == 1


@pytest.mark.parametrize(
    "source",
    [
        "16 DURGASHTAMI 07-10-2027 THURSDAY",  # 7 Oct 2027 is a Thursday
        "02 December 2026 (Wednesday)",
        "S. No.: 1., Occasion/ Festival: Bhogi, Date: 14.01.2027, Day: Thursday",
        "26 January 2026 Monday Republic Day",
        "12 weeks: Friday, April 17, 2026",
    ],
)
def test_a_correct_pair_gives_no_note(source):
    day = find_dates(source)[0]
    assert printed_weekdays(source)  # the pair was found ...
    assert date_warnings(f"The date is {day.text} [S1].", [source]) == []  # ... and is right


def test_a_date_without_a_weekday_gives_no_note():
    source = "The exams are postponed to 04.01.2027 for all programmes."
    assert printed_weekdays(source) == []
    assert date_warnings("Exams start on 04.01.2027 [S1].", [source]) == []


@pytest.mark.parametrize(
    "source",
    [
        "17. | DEEPAVALI 29-O9-2027 | FRIDAY",  # OCR read a letter O in the date
        "17. | DEEPAVALI 29-09-2027 | FRlDAY",  # OCR read l for I in the weekday
        "17 DEEPAVALI 29-09-2027 18 DURGASHTAMI FRIDAY",  # words between: not a pair
        "Friday, April 17, 2026 Saturday, April 18, 2026",  # Saturday touches two dates
        # an OCR calendar row whose columns were merged: lists of dates and of weekdays
        "Alumni Day, 16.12.2025 18.12.2025: 29.09.2027 18.04.2026, Tuesday Thursday: Saturday",
    ],
)
def test_ocr_noise_and_ambiguous_lines_give_no_note(source):
    answers = "On 29-09-2027 [S1]. On 17 April 2026 [S1]. On 18 April 2026 [S1]."
    assert date_warnings(answers, [source]) == []


CORRIGENDUM = "17 DEEPAVALI 29-09-2027 29-10-2027 FRIDAY"  # Circular 16: printed as / read as


def test_a_corrigendum_settles_the_date_so_no_note():
    """The full answer cites the holiday list AND Circular 16: no false warning."""
    answer = (
        "Deepavali 2027 is on 29-10-2027 (Friday), corrected by Circular 16 [S2]. "
        "The List of Holidays 2027 had printed 29-09-2027 [S1]."
    )
    assert printed_weekdays(CORRIGENDUM) == []  # a list of dates: no pair
    assert date_warnings(answer, [DEEPAVALI_ROW, CORRIGENDUM]) == []
    assert date_warnings("It is on 29-10-2027 [S1].", [CORRIGENDUM]) == []
    # the holiday list alone still gets the note
    assert date_warnings(answer, [DEEPAVALI_ROW]) == [WARNING]


def test_only_dates_in_the_answer_are_checked():
    assert date_warnings("Holi is on 22-03-2027 [S1].", [DEEPAVALI_ROW]) == []


def test_weekday_on_its_own_line_is_not_paired():
    assert printed_weekdays("DEEPAVALI 29-09-2027\nFRIDAY") == []


# --- through /ask -------------------------------------------------------------------------


@pytest.fixture
async def member(db_client, db_session, settings):
    ws = await make_workspace(db_session)
    await make_doc_with_chunks(
        db_session,
        ws,
        [f"List of holidays 2027. {DEEPAVALI_ROW}. 16 DURGASHTAMI 07-10-2027 THURSDAY"],
        title="List of Holidays 2027",
    )
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    return user


async def test_the_answer_keeps_the_date_and_adds_the_note(app, db_client, member):
    use_llm(app, "Deepavali 2027 is on 29-09-2027 (Friday) [S1].")
    _, events = await ask(db_client, "When is Deepavali holiday 2027?")
    done = last(events)
    assert done["answer_type"] == "answer"
    assert done["content"].startswith("Deepavali 2027 is on 29-09-2027 (Friday) [S1].")
    assert done["content"].endswith(WARNING)
    assert done["checks"]["date_warnings"] == 1


async def test_a_correct_date_gets_no_note(app, db_client, member):
    use_llm(app, "Durgashtami 2027 is on 07-10-2027 [S1].")
    _, events = await ask(db_client, "When is Durgashtami holiday 2027?")
    assert "Note:" not in last(events)["content"]
    assert last(events)["checks"]["date_warnings"] == 0


async def test_the_check_can_be_switched_off(app, db_client, member):
    app.state.settings.DATE_CHECK = False
    try:
        use_llm(app, "Deepavali 2027 is on 29-09-2027 [S1].")
        _, events = await ask(db_client, "When is Deepavali holiday 2027?")
        assert "Note:" not in last(events)["content"]
        assert "date_warnings" not in last(events)["checks"]
    finally:
        app.state.settings.DATE_CHECK = True


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (
            "21 April 2027 (Friday) to 30 April 2027 (Sunday) [S1]",
            "21 April 2027 (Wednesday) to 30 April 2027 (Friday) [S1]",
        ),
        ("It is on Monday, 21.04.2027.", "It is on Wednesday, 21.04.2027."),
        ("21 April 2027 (Wednesday)", "21 April 2027 (Wednesday)"),
        ("30.10.2026, Wednesday", "30.10.2026, Wednesday"),  # printed so: the note tells it
        ("Open Monday to Friday.", "Open Monday to Friday."),
        ("30 April (Sunday)", "30 April (Sunday)"),  # no year: the calendar can't tell
    ],
)
def test_a_weekday_the_ai_made_up_is_corrected(answer, expected):
    """D86: the AI wrote "21 April 2027 (Friday)"; the table prints Wednesday."""
    sources = [
        "Details: Registration, Date: 21.04.2027 30.04.2027, Day: Wednesday Friday",
        "Meeting: 30th Council, Date: 30.10.2026, Day: Wednesday",
    ]
    assert with_right_weekdays(answer, sources) == expected


RANGES = [
    "Exams: 30.11.2026 to 12.12.2026, Monday to Saturday [S1]",
    "The exams run from 30 November 2026 to 12 December 2026 (Monday to Saturday).",
    "Exams: 30.11.2026 \u2013 12.12.2026, Monday \u2013 Saturday",
    "From 01.07.2026 to 31.07.2026, Monday to Friday, 9 am",
    "Held on 30.11.2026 and 12.12.2026, Monday and Saturday",
]


@pytest.mark.parametrize("line", RANGES)
def test_the_weekdays_of_a_range_belong_to_no_single_date(line):
    """D86: the demo showed "the document lists this date as Monday, but 12.12.2026 is a
    Saturday" for a right row, and "Monday to Friday" could become "Friday to Friday"."""
    row = "Activity: Exams, Date(s): 30.11.2026 to 12.12.2026, Day: Monday to Saturday"
    assert date_warnings(line, [row]) == []
    assert date_warnings(line, [line]) == []
    assert with_right_weekdays(line, []) == line
    assert with_right_weekdays(line, [row]) == line
