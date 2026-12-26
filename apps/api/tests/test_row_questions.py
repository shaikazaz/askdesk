"""D98: what a row says besides its date: tentative or not, right or wrong, its office, a month
without a day; deadlines and no meetings; and every part of a question. The calendar is invented."""

import datetime as dt

import pytest

from app.ingest.parsing import _without_stray_spaces
from app.services.request import whole_parts
from app.services.rows import last_day
from app.services.window import month_window
from tests.test_conditions_and_parts import EVEN, GLASS, ODD, STONE, event, row, told

D = dt.date
FAIRS = "\n".join([
    "Events AY 2031-32",
    event(1, "24 Lamp Lecture", GLASS, "14.07.2031, Day: Monday"),
    event(2, "25th Lamp Lecture", GLASS, "15.09.2031, Day: Monday"),
    event(3, "Mirror Show", STONE, "06.10.2031 08.10.2031, Day: Monday Wednesday"),
    event(4, "International Meeting on Prisms (I-PRIM)", GLASS, "03.11.2031, Day: Monday"),
    event(5, "Open House", STONE, "November 2031 (3rd week)"),
    event(6, "Winter Glass Camp", GLASS, "29.12.2031 02.01.2032, Day: Monday Friday"),
    event(7, "Skating Cup", STONE, "31.12.2031 01.01.2031, Day: Wednesday Thursday"),
    event(8, "International Meeting on Prisms (I-PRIM)", GLASS, "09.02.2032, Day: Monday"),
    event(9, "3-Dayscourse on kiln history", STONE, "10.02.2032, Day: Friday"),
    event(10, "Founders Day", STONE, "April 2032 (Tentative)"),
])  # fmt: skip
MEETINGS = "\n".join([
    "Board Meetings (Tentative) AY 2031-32",
    row(1, "8th Safety Board Meeting", "13.08.2031", "Wednesday"),
    row(2, "9th Safety Board Meeting", "15.10.2031", "Wednesday"),
    row(3, "10th Safety Board Meeting", "11.02.2032", "Wednesday"),
])  # fmt: skip
SUMMER = "\n".join([
    EVEN,
    row(7, "Commencement of Summer Break for Students", "10.06.2032", "Thursday"),
    row(8, "Commencement of Odd Semester AY 2032-33 classes (Tentative)", "02.08.2032"),
])  # fmt: skip
ALL = (ODD, SUMMER, FAIRS, MEETINGS)


@pytest.mark.parametrize(
    ("question", "has", "lacks"),
    [
        # a title that says "tentative" for all rows of its table
        ("Is the date of the 9th Safety Board Meeting final or tentative?",
         ["Tentative, not final", "in the title of the table", "15.10.2031"], ["13.08.2031"]),
        ("Are the Safety Board meeting dates confirmed?",
         ["Tentative", "13.08.2031", "15.10.2031", "11.02.2032"], []),
        ("When is the 9th Safety Board Meeting?", ["15.10.2031", "(tentative)"], []),
        ("Is Founders Day tentative?", ["Tentative, not final", "April 2032"], []),
        ("Is the date of the Mirror Show tentative?", ["does not mark", "06.10.2031"], []),
        ("Which events are tentative?", ["Founders Day", "All 3 entries of the table"], []),
        # one date checked, not a report about the whole document
        ("Is the date printed for the Skating Cup correct?",
         ["looks wrong", "ends before it starts"], ["kiln", "Mirror"]),
        ("Does the weekday of the Mirror Show match its date?",
         ["Nothing looks wrong", "06.10.2031"], ["looks wrong."]),
        ("Are the dates of the course on kiln history consistent with their weekdays?",
         ["looks wrong", "it is a Tuesday"], ["Skating"]),
        # the office
        ("Who organises the Mirror Show?", [STONE], [GLASS]),
        ("Which office is responsible for the Winter Glass Camp?", [GLASS], [STONE]),
        ("When is the Mirror Show, who organises it, and when is Founders Day?",
         ["06.10.2031", STONE, "April 2032"], []),
        # deadlines are no meetings and no events
        ("What are the deadlines in August 2031?", ["1 last date", "11.08.2031"], ["13.08.2031"]),
        ("List all last dates of the even semester.", ["05.02.2032", "19.02.2032"], ["11.02.2032"]),
        ("What is the deadline for the 9th Safety Board Meeting?",
         ["15.10.2031", "day of the meeting itself, not as a deadline"], []),
        # over the end of a year
        ("Which events start in December 2031 and end in January 2032?",
         ["2 entries", "Winter Glass Camp", "Skating Cup", "Please check"], ["Mirror"]),
        ("Which events start in January 2032 and end in February 2032?", ["has no entry"], []),
        ("What events are going on on 1 January 2032?", ["Winter Glass Camp", "Skating Cup"], []),
        # every time one thing takes place
        ("How many times is I-PRIM held, and when?", ["2 times", "03.11.2031", "09.02.2032"], []),
        ("What are the dates of the Lamp Lecture?", ["14.07.2031", "15.09.2031"], []),
        # days between events and meetings, which belong to no semester
        ("How many days are between the Mirror Show and the 9th Safety Board Meeting?",
         ["7 days from 08.10.2031"], []),
        ("How long is the gap between the 8th and the 9th Safety Board Meetings?",
         ["63 days"], []),
        ("How many days are there from the last day of teaching to the first day of the end-term "
         "examinations in the odd semester?", ["14 days"], []),
        (
            "How many days are there between the Mirror Show and the last day of teaching in the "
            "odd semester?",
            ["47 days from 08.10.2031"],
            [],
        ),
        ("Is the day of the week for the Mirror Show correct?", ["Nothing looks wrong"], []),
        # a month without a day
        (f"Which events does the {STONE} conduct in November 2031?",
         ["Open House: November 2031 (3rd week)"], ["Mirror"]),
        (f"Which events does the {STONE} hold between October and November 2031?",
         ["lists 1", "Mirror Show", "without an exact day", "November 2031 (3rd week)"],
         ["Skating"]),
        # every part, each planned as a question of its own
        ("When do classes begin in the odd semester, how long is the Winter Glass Camp, and when "
         "is the Mirror Show?", ["04.08.2031", "5 calendar days", "06.10.2031"], []),
        ("How long is the summer break?", ["only one date", "10.06.2032"], ["days from"]),
        ("When do odd semester classes commence?", ["04.08.2031"], ["02.08.2032"]),
        ("What time does the Mirror Show start?", None, []),  # answer.py says what is missing
    ],
)  # fmt: skip
def test_answered_from_the_rows(question, has, lacks):
    answer = told(question, *ALL)
    if has is None:
        assert answer is None
        return
    assert answer is not None, question
    assert all(x in answer for x in has), answer
    assert not any(x in answer for x in lacks), answer


def test_an_event_of_another_office_or_month_is_no_line_of_the_answer():
    """A small AI gave a department the events of three others, each with its right date."""
    from app.services.evidence import gather, without_foreign_rows
    from tests.test_conditions_and_parts import documents

    fairs = "\n".join([
        "Events AY 2031-32",
        event(1, "Glass Seminar", GLASS, "14.01.2032"),
        event(2, "KILNFEST", STONE, "06.02.2032"),
        event(3, "3-Dayscourse on kiln history", STONE, "22.02.2032"),
        event(4, "Glass Excursion", GLASS, "16.04.2032"),
    ])  # fmt: skip
    question = f"What is the {GLASS} showing the visitors in January and February 2032?"
    evidence = gather(question, documents(fairs), years={2031})
    lines = [
        "- Hosting the Glass Seminar on 14 January 2032 [S1]",
        "- Hosting the KILNFEST on 6 February 2032 [S1]",
        "- Hosting the 3-Days course on kiln history on 22 February 2032 [S1]",
        "- Hosting the Glass Excursion on 16 April 2032 [S1]",
    ]
    kept, out = without_foreign_rows("\n".join(lines), question, evidence, {2031})
    assert kept == lines[0] and out == lines[1:]


@pytest.mark.parametrize(
    "question",
    [
        "Is the glass furnace tentative?",  # nothing of this name
        "Is the date of birth on my form correct?",  # the reader's own mistake
        "Who organises the parking?",
        "What are the deadlines for the hostel in August 2031?",  # a limit nobody applied
        "Which glass events start in December 2031 and end in January 2032?",
        "Is it right that the fees are fixed?",
    ],
)
def test_a_word_that_is_not_understood_leaves_the_question_to_the_ai(question):
    assert told(question, *ALL) is None


def test_the_next_academic_year_in_the_calendar_of_this_one():
    from app.services.evidence import completed, gather
    from tests.test_conditions_and_parts import documents
    from tests.test_evidence import as_sources

    for question in (
        "When do odd semester classes start in AY 2032-33?",
        "Is the start date of the odd semester 2032-33 confirmed?",
    ):
        found = gather(question, documents(*ALL), years={2032})
        answer = completed("", found, as_sources(found.hits()))[0]
        assert "02.08.2032" in answer and "Tentative" in answer and "2031" not in answer
    # the other dates of the document are of another year
    assert not gather("When are the midterm examinations in AY 2032-33?", documents(*ALL),
                      years={2032}).direct  # fmt: skip


def test_an_end_with_a_misprinted_year():
    assert last_day([D(2031, 12, 31), D(2031, 1, 1)]) == D(2032, 1, 1)
    assert last_day([D(2031, 12, 31), D(2031, 6, 1)]) == D(2031, 12, 31)  # half a year: no guess
    assert last_day([D(2031, 5, 1), D(2031, 5, 3)]) == D(2031, 5, 3)


def test_one_whole_month():
    window = month_window("deadlines in February", {2031})
    assert (window.start, window.end) == (D(2032, 2, 1), D(2032, 2, 29))
    assert month_window("in May I apply", {2031}) is None  # a month only with its year
    assert month_window("in June and July", {2031}) is None


def test_parts_that_can_be_asked_alone():
    assert len(whole_parts("When is A Day, how long is the break and when is B Day?")) == 3
    assert whole_parts("When is A Day and who runs it?") == []
    assert whole_parts("When is A Day?") == []


class _Page:
    def __init__(self, chars):
        self.chars = chars

    def filter(self, keep):
        return _Page([c for c in self.chars if keep(c)])


def _char(text, x0, x1):
    return {"object_type": "char", "text": text, "x0": x0, "x1": x1, "top": 10, "bottom": 20}


def test_a_space_on_top_of_two_letters_is_dropped_and_a_real_one_stays():
    drawn_over = [_char("s", 0, 5), _char("h", 5, 10), _char("e", 10, 15), _char(" ", 8, 12)]
    assert " " not in [c["text"] for c in _without_stray_spaces(_Page(drawn_over)).chars]
    between = [_char("s", 0, 5), _char(" ", 4.9, 8.1), _char("e", 8, 13)]
    assert " " in [c["text"] for c in _without_stray_spaces(_Page(between)).chars]
