"""D99: weak answers about notices, policies, reports and manuals. Everything here is invented."""

import datetime as dt
import uuid
from types import SimpleNamespace

import pytest

from app.services.citations import looks_not_found
from app.services.context import Source
from app.services.date_audit import asks_for_check, mentions_check
from app.services.evidence import Evidence
from app.services.holidays import asked_about, day_plan
from app.services.limits import by_range, percent_row, right_comparison
from app.services.meaning import other_number
from app.services.personal_records import classify
from app.services.plan import Fact, Plan, check_plan
from app.services.quoted_rule import (
    all_of_them,
    asks_who,
    best_sentence_first,
    denied_but_said,
    made_up,
    right_line,
    rule_for,
    said_there,
    sentences_of,
)
from app.services.row_questions import by_office_and_days, by_same_span, by_series_edge
from app.services.rows import rows_of
from app.services.search import SearchHit
from app.services.short_answer import cleaned, is_yes_no, length_notes, worth_a_second_look
from app.services.verdict import rule_instead, without_wrong_no


def source(n: int, content: str, title: str = "Kiln Rules") -> Source:
    return Source(
        n=n, chunk_id=uuid.uuid4(), document_id=uuid.uuid4(), title=title, doc_date=None, page=1,
        section=None, is_ocr=False, content=content, label=f"[S{n}] {title}",
    )  # fmt: skip


def hit(content: str, title: str = "Paper", day: dt.date | None = None) -> SearchHit:
    document = SimpleNamespace(id=uuid.uuid4(), title=title, doc_date=day, applies_to=None)
    chunk = SimpleNamespace(
        id=uuid.uuid4(), content=content, page=1, section=None, is_ocr=False, chunk_index=0
    )
    return SearchHit(chunk, document, 0.0, None, None, None)


# --- questions with "I" that are about the rules ------------------------------------------------


@pytest.mark.parametrize(
    ("question", "kind"),
    [
        ("My CGPA is 7.2 and I wrote a paper. Am I eligible for the grant?", None),
        ("What grade do I get if my attendance is too low?", None),
        ("What is my attendance?", "personal"),
        ("Show me my marks", "personal"),
        ("my cgpa please", "personal"),
    ],
)
def test_a_rule_question_is_no_personal_one(question, kind):
    assert classify(question) == kind


@pytest.mark.parametrize(
    ("question", "who"),
    [
        ("Who signs the kiln form?", True),
        ("By whom is the form signed?", True),
        ("When is it due, and who signs it?", True),
        ("What happens to students who have not paid?", False),
        ("Is there a fine for people who smoke?", False),
    ],
)
def test_who_asks_only_when_it_asks(question, who):
    assert asks_who(question) is who


# --- the sentence that is about the question ----------------------------------------------------

LATE = source(2, "Entry is complete only after the glass tutor approves the list of kilns.")


def test_the_piece_with_the_sentence_is_read_first():
    other = [
        hit(f"The office opens at {i} and answers every letter within a week.") for i in range(6)
    ]
    late = hit(LATE.content)
    question = "Whose approval completes the list of kilns?"
    assert best_sentence_first(question, [*other, late], 5)[0] is late
    assert best_sentence_first("What is the colour?", [*other, late], 5) == [*other, late]


def test_a_sentence_is_shown_before_not_found_is_said():
    s = source(
        1, "No firing will be held on Sundays or on 14, 15 and 16 May 2031 (Lantern Feast). th 3"
    )
    question = "On which May dates will no firing be held because of the Lantern Feast?"
    said = said_there(question, [s])
    assert "14, 15 and 16 May 2031" in said and "th 3" not in said and said.endswith("[S1].")
    assert all_of_them("The feast is on 15 May 2031 [S1].", question, [s]) == said
    assert said_there("What is the dress code of the Lantern Feast dinner?", [s]) == ""


def test_the_second_look_is_only_for_many_pieces_and_no_list():
    nothing, rows = Evidence(), Evidence(plan=Plan("list", [Fact("", "Lamp Fair", ())]))
    assert worth_a_second_look("Who signs the kiln form?", nothing, 12)
    assert not worth_a_second_look("Who signs the kiln form?", nothing, 3)  # it read them all
    assert not worth_a_second_look("List all kilns of the town", nothing, 12)
    assert not worth_a_second_look("Who signs the kiln form?", rows, 12)


def test_a_sentence_about_another_day_is_no_answer():
    s = source(1, "The postponed firings will now start from 4 May 2031 in the east hall.")
    assert said_there("Which postponed firings start on 5 May 2031 in the east hall?", [s]) == ""


def test_words_that_stand_in_no_source_are_made_up():
    s = source(1, "Expected outcome: one publication or one patent to be filed by the group.")
    question = "Which two outcomes are accepted?"
    assert made_up("The two outcomes are a report and a presentation [S1].", question, [s])
    assert not made_up("A publication or a patent [S1].", question, [s])
    other = source(2, "The office is open in the morning.")
    assert not made_up("A publication or a patent [S2].", question, [s, other])  # wrong number


def test_the_opposite_line_is_not_the_answer():
    s = source(
        1,
        "Leave is given by:\n\u2022 Non-Glazed guilds / Teams: Director - Kiln Affairs\n"
        "\u2022 Glazed Guilds / Teams: Head of the Workshop\n\u2022 Sports: Director - Sports",
    )
    wrong = "The Director - Kiln Affairs gives it for Non-Glazed guilds [S1]."
    assert "Head of the Workshop" in right_line(wrong, "Who gives leave for glazed guilds?", [s])
    asked = "Who gives leave for non-glazed guilds?"
    assert right_line(wrong, asked, [s]) == wrong


def test_sentences_keep_titles_and_lose_paragraph_numbers():
    text = "9.1 Riders using the shuttle shall carry a valid card at all times. "
    text += "The Ph. D tutors ride free of charge."
    assert sentences_of(text) == [
        "Riders using the shuttle shall carry a valid card at all times.",
        "The Ph. D tutors ride free of charge.",
    ]
    s = source(
        1,
        "9.1 Riders using the shuttle need a card upon payment of the annual shuttle subscription.",
    )
    assert rule_for("How much is the annual shuttle subscription?", [s]) == ""


def test_a_wrong_not_mentioned_is_corrected():
    s = source(
        1,
        "The hall is closed. If required, a compensatory firing will be scheduled at a later date.",
    )
    question = "Will there be a compensatory firing for 3 May?"
    text = "No, the notice does not mention any compensatory firing for this day [S1]."
    assert "If required" in denied_but_said(text, question, [s])
    assert denied_but_said("It does not mention any parking [S1].", question, [s]) == ""


# --- numbers compared by code -------------------------------------------------------------------


def test_a_wrong_comparison_is_turned_round():
    assert right_comparison("70% is more than 75%.") == "70% is less than 75%."
    assert right_comparison("80% is more than 75%.") == "80% is more than 75%."
    assert right_comparison("5% is more than 7 days") == "5% is more than 7 days"


def test_lengths_are_compared():
    s = source(1, "The course should be a minimum of twelve (12) weeks in duration.")
    (note,) = length_notes("Does a course of 8 weeks count?", [s])
    assert "8 weeks is less than the minimum of 12 weeks" in note and "breaks" in note
    late = source(
        1, "Claims for travel costs must reach the finance desk within 34 days of the trip."
    )
    said = rule_for("My trip ended 40 days ago. Can I still claim the travel costs?", [late])
    assert "within 34 days" in said and "40 days is more than 34 days" in said


REPORT = "\n".join(
    [
        "Test: Zincol, Result: 20.6, Unit: g/dL, Reference range: 13.0 - 17.0",
        "Test: Sugar, resting, Result: 90.0, Unit: mg/dL, Reference range: 70.0 - 100.0",
        "Test: Borate, Result: 0.6, Unit: mg/dL, Reference range: 0.7 - 1.3",
    ]
)


def test_values_and_their_ranges():
    rows = rows_of([hit(REPORT)])
    text = by_range("Which lab values are outside the reference range?", rows)
    shown = " ".join(f.text for f in text.facts)
    assert "Zincol: 20.6 g/dL, above" in shown and "Borate: 0.6 mg/dL, below" in shown
    assert "Sugar" not in shown and "2 of 3" in text.lead
    (one,) = by_range("Is the resting sugar of the guest normal?", rows).facts
    assert "within the printed range 70.0 - 100.0" in one.text
    assert by_range("Which values are normal in the kitchen budget?", rows) is None
    assert by_range("Who signed the report?", rows) is None


def test_the_row_of_the_asked_kind_decides():
    table = source(
        1,
        "Kind | Maximum leave\nInter town games / Large fairs | 10% per course\n"
        "Intra town games / Club evenings | 5% per course",
    )
    question = "Is a leave of 10% allowed for an intra town club evening?"
    said = percent_row("Yes, 10% is allowed [S1].", question, [table])
    assert "5% per course [S1]" in said and said.endswith("10% is more than 5% [S1].")
    assert percent_row("Yes, it is [S1].", "Is 10% allowed for a town?", [table]) == ""  # both fit
    other = "Can a student with 70% attendance write the test of that course?"
    guild = source(1, "Student guild members | 15% per course\nTown games | 10% per course")
    assert percent_row("No, it needs 75% [S1].", other, [guild]) == ""  # another table
    assert percent_row("Yes, it is [S1].", "Is it allowed for a club evening?", [table]) == ""


def test_a_manual_without_dates_gets_no_date_check():
    rows = rows_of([hit("Code: Q43, Meaning: Lid open, What to do: Close the lid")])
    assert not check_plan(rows).facts


# --- Yes and No ---------------------------------------------------------------------------------


def test_a_no_against_its_reason_goes():
    question = "Did the evening concerts still take place on the day the hall was closed?"
    text = "No, all lessons are cancelled, and the evening concerts will continue as planned [S1]."
    assert without_wrong_no(text, question).startswith("All lessons")
    duty = "Do I have to be free of debts to get the grant?"
    assert (
        without_wrong_no("No, a minimum of two years without debts for the grant [S1].", duty)[:2]
        == "A "
    )
    kept = "No, the concerts were cancelled [S1]."
    assert without_wrong_no(kept, question) == kept


def test_a_yes_against_the_limit_becomes_the_rule():
    text = "Yes, the maximum leave for club events inside the town is 5% per course [S1]."
    assert rule_instead(text, "Is a leave of 10% allowed for a club event?").endswith(
        "10% is more than 5% [S1]."
    )


def test_the_comparison_of_the_ai_goes_and_the_rule_stays():
    text = "Yes, the maximum leave for club events is 5% per course, which is less than 10%. [S1]"
    said = rule_instead(text, "Is a leave of 10% allowed for a club event?")
    assert said.startswith("The maximum leave") and said.endswith("10% is more than 5% [S1].")


def test_an_error_code_is_no_error_in_a_date():
    assert not mentions_check("Which error code means that the lid is open?")
    assert asks_for_check("Are there errors in the dates of the calendar?")


def test_did_questions_with_a_when_clause_are_yes_no():
    assert is_yes_no("Did the concert take place when the hall was closed?")
    assert not is_yes_no("Is the concert open, and when does it start?")


def test_a_misspelled_not_found_is_not_an_answer():
    assert looks_not_found("No FOUND [S1]") and not looks_not_found("No, it is closed [S1].")
    assert cleaned("No FOUND [S1]", "What grade?", {1: LATE}) == ""


# --- dates --------------------------------------------------------------------------------------


def test_the_seventh_is_not_the_fifth():
    assert other_number("7th semester exams", "B. Tech 5th Semester")
    assert not other_number("7th semester exams", "7th Semester (Regular)")
    assert not other_number("semester exams", "5th Semester")


def table(name: str, *dates: str) -> str:
    return f"S. No.: 1., Name of the Event: {name}, Office: Kiln Office, Date: {' '.join(dates)}"


FAIRS = rows_of(
    [
        hit(
            "\n".join(
                [
                    table("7th Ember Board Meeting", "05.03.2031"),
                    table("8th Ember Board Meeting", "11.06.2031"),
                    table("Lamp Day", "13.05.2031"),
                    table("Glass Day", "16.05.2031"),
                    table("Town Glass Day", "16.05.2031"),
                    table("Clay Day", "19.05.2031"),
                    table("Kiln Contest - Town Round", "02.05.2031", "03.05.2031"),
                ]
            )
        )
    ]
)


DUE = ("01.12.2031", "21.05.2032")


def test_the_last_of_a_series():
    question = "When does the Ember Board meet for the last time in this academic year?"
    (last,) = by_series_edge(question, FAIRS, None).facts
    assert "8th Ember" in last.text and "11.06.2031" in last.text
    (first,) = by_series_edge("When is the first Ember Board Meeting?", FAIRS, None).facts
    assert "7th Ember" in first.text
    assert by_series_edge("When is the last Lamp Day?", FAIRS, None) is None  # no series
    due = rows_of([hit("\n".join(table("Last Date for Clay Orders", d) for d in DUE))])
    assert by_series_edge("When is the last date for clay orders?", due, None) is None


def test_two_events_in_one_week():
    def said(question: str) -> str:
        return by_same_span(question, FAIRS, None).lead

    assert said("Are Lamp Day and Glass Day in the same week?").startswith("Yes, in the same week")
    assert said("Are Glass Day and Clay Day in the same week?").startswith("No, not in the same")
    assert said("Are Glass Day and Clay Day in the same month?").startswith(
        "Yes, in the same month"
    )
    unclear = "Are Lamp Day and the Kiln Contest in the same week?"
    assert by_same_span(unclear, FAIRS, None) is None  # two days


def test_an_office_and_its_days():
    question = "Which department holds the town round of the Kiln Contest, and on which days?"
    (fact,) = by_office_and_days(question, FAIRS, None).facts
    assert "Kiln Office" in fact.text and "02.05.2031 to 03.05.2031" in fact.text
    assert by_office_and_days("Which department holds the exam?", FAIRS, None) is None


def test_a_day_that_was_made_a_working_day():
    old = hit("1 LANTERN FEAST 13-05-2031 TUESDAY", "List of Holidays 2031", dt.date(2031, 1, 1))
    new = hit(
        "Hence, 13 May 2031 (Tuesday) is declared as working day, and 14 May 2031 (Wednesday) is\n"
        "declared as a General Holiday.",
        "Circular 2",
        dt.date(2031, 5, 1),
    )
    today = dt.date(2031, 5, 2)
    asked = asked_about("Is 13 May 2031 a working day?", today)
    assert day_plan(asked, [old, new]).facts[0].text.startswith("Yes, 13 May 2031")
    assert day_plan(asked, [old]).facts[0].text.startswith("No, 13 May 2031")
    assert day_plan(asked_about("Is 20 May 2031 a working day?", today), [old, new]) is None


def test_the_newest_change_of_a_date_comes_first():
    def said(change: str, day: dt.date) -> str:
        first = hit(
            "Details: Last Day of Firing, Date: 30.05.2031", "Calendar", dt.date(2031, 1, 1)
        )
        later = hit(change, "Circular 9", day)
        plan = Plan("fields", [Fact("", "Last Day of Firing: 30.05.2031", tuple(rows_of([first])))])
        plan.conflicts = rows_of([later])
        return plan.answer({first.chunk.id: 1, later.chunk.id: 2})

    moved = "The last day of firing will now be 02 June 2031 instead of 30 May 2031."
    assert said(moved, dt.date(2031, 5, 1)).startswith("The newest document about this changes")
    # an older paper, or one that does not speak of a change, does not come first
    assert said(moved, dt.date(2030, 5, 1)).startswith("From Calendar")
    assert said("The last day of firing is 02 June 2031.", dt.date(2031, 5, 1)).startswith("From")
