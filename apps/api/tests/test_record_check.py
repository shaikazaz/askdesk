"""D91: a value must stand for what the sentence says it stands for. The wrong sentences are the
kinds the checker let through on 24 Dec 2026, on an invented document."""

import datetime as dt
import uuid

import pytest

from app.services.context import Source
from app.services.datecheck import with_right_weekdays
from app.services.grounding import ground_answer
from tests.test_meaning import DAYS_EVEN, DAYS_ODD, EVEN, EVENTS, ODD, TITLE


def source(n, text, **kw):
    base = {"doc_date": dt.date(2031, 7, 1), "page": n, "section": None, "is_ocr": False}
    return Source(
        n=n,
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid5(uuid.NAMESPACE_DNS, TITLE),
        title=TITLE,
        content=text,
        label=f"[S{n}] {TITLE}",
        **(base | kw),
    )


SOURCES = {
    1: source(1, ODD),
    2: source(2, EVEN),
    3: source(3, DAYS_ODD, section="Training Days for the Odd Semester"),
    4: source(4, DAYS_EVEN, section="Training Days for the Even Semester"),
    5: source(5, EVENTS),
    6: source(6, "Rules\nThe library is open to every member of the plant on all working days."),
}


def kept(text, question="What about it?"):
    return ground_answer(text, SOURCES, question=question, whole_dates=True).text


@pytest.mark.parametrize(
    ("claim", "question"),
    [
        # a verdict without a value: nobody can check it
        ("The monthly figures match the printed totals [S3][S4].", "Do the figures agree?"),
        ("There is no combined difference [S3][S4].", "Is there a difference?"),
        ("Difference between the semesters: 0 days [S3][S4].", "What is the difference?"),
        ("The earliest deadline is in the Even Semester [S1][S2].", "Which one is earliest?"),
        # another year than the source prints, also when the question said it
        ("The LAB-2 marks are due on 26 April 2031 [S2].", "When are LAB-2 marks due?"),
        ("Yes, 26 April 2031 is correct for LAB-2 [S2].", "Is 26 April 2031 right for LAB-2?"),
        # a value of the other semester
        ("Training days of the even semester: 80 [S3].", "Training days, even semester?"),
        ("The even semester ends teaching on 28.11.2031 [S1].", "Last teaching day, even?"),
        # a value of another month
        ("- February-32: 21 days [S4]", "Training days in February?"),
        # the date of one row under the name of another
        (
            "The LAB-2 marks for the Workshop Practical Examinations are due on 03.11.2031 [S1].",
            "When are the LAB marks due?",
        ),
    ],
)
def test_a_wrong_sentence_is_removed(claim, question):
    assert kept(claim, question) == ""


@pytest.mark.parametrize(
    ("claim", "question"),
    [
        ("The LAB-2 marks are due on 26 April 2032 [S2].", "When are LAB-2 marks due?"),
        ("The even semester has 84 training days in total [S4].", "Training days, even?"),
        ("- February-32: 20 days [S4]", "Training days in February?"),
        ("The Glass Blowing Demo is organised by the Department of Materials [S5].", "Who?"),
        ("Teaching ends on 28 November 2031 in the odd semester [S1].", "When does it end?"),
        ("The library is open to every member of the plant [S6].", "Who may use the library?"),
        ("The Founders Fair takes place from 20 to 21 February 2032 [S5].", "When is the fair?"),
        (
            "You wrote 26 April 2031, but the document prints 26.04.2032 for LAB-2 [S2].",
            "Is 26 April 2031 right for LAB-2?",
        ),
    ],
)
def test_a_right_sentence_stays(claim, question):
    assert kept(claim, question) == claim


def test_only_the_wrong_line_of_a_list_goes():
    text = "- LAB-1 marks: 08.03.2032 [S2]\n- LAB-2 marks: 26.04.2031 [S2]"
    assert kept(text, "When are the LAB marks due?") == "- LAB-1 marks: 08.03.2032 [S2]"


def test_a_true_date_gets_the_source_that_prints_it():
    """ "29 April 2027, Thursday [S8]" was true and stood in the piece beside [S8]."""
    text = "The LAB-2 marks of the even semester are due on 26 April 2032 [S5]."
    assert kept(text, "When are LAB-2 marks due?") == text.replace("[S5]", "[S2]")


def test_no_source_is_found_for_a_date_that_none_prints():
    assert kept("The LAB-2 marks are due on 25 April 2032 [S5].", "When are they due?") == ""


def test_a_quoted_weekday_is_never_changed():
    question = "It says 26 April 2031, Monday. Is that right?"
    text = "The question says 26 April 2031, Monday."
    assert with_right_weekdays(text, [EVEN, question]) == text
    assert "Saturday" in with_right_weekdays(text, [EVEN])  # an AI's own mistake still is
