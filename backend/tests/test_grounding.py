"""D100: every sentence of an answer needs a source that supports it (grounding.py)."""

import uuid

import pytest

from app.services.rag.context.context import Source, make_label
from app.services.rag.grounding.grounding import ground_answer, missing_parts, split_sentences


def src(n, content, title="Circular", date="2026-11-18", page=1) -> Source:
    label = make_label(n, title, date, page, None, False)
    return Source(
        n, uuid.uuid4(), uuid.uuid4(), title, date, page, None, False, content, label
    )  # fmt: skip


def check(answer, *contents, question="", trusted=""):
    sources = {n: src(n, c) for n, c in enumerate(contents, start=1)}
    return ground_answer(answer, sources, question=question, trusted=trusted)


def reasons(grounded) -> list[tuple[str, list[str]]]:
    return [(d["reason"], d["missing"]) for d in grounded.dropped]


RULE = "Students need a minimum of 75% attendance in every course."
EXAMS = (
    "Table columns: Programme | From | To\n"
    "First Semester (Regular) | 04.01.2027 (Monday) | 19.01.2027 (Tuesday)\n"
    "Arrear Examinations | 20.01.2027 (Wednesday) | 23.01.2027 (Saturday)"
)


# --- citations --------------------------------------------------------------------------------


def test_a_supported_answer_is_unchanged():
    text = "The minimum attendance is 75% [S1]."
    out = check(text, RULE)
    assert (out.text, out.kept, out.changed) == (text, 1, False)


def test_a_sentence_without_a_source_is_dropped():
    out = check("The minimum attendance is 75% [S1]. The dean may allow less.", RULE)
    assert out.text == "The minimum attendance is 75% [S1]."
    assert reasons(out) == [("no_citation", [])]


def test_a_forgotten_citation_is_added_only_when_one_source_has_every_number():
    text = "The minimum attendance in every course is 75%."
    assert check(text, "Fees are due.", RULE).text == text[:-1] + " [S2]."
    assert check("The minimum attendance in every course is 65%.", RULE).kept == 0
    assert check("Attendance in every course is needed.", RULE).kept == 0  # no number: no proof


def test_the_citation_at_the_end_covers_its_paragraph_only():
    out = check("Attendance is counted. The minimum is 75% [S1].\n\nCourses are hard.", RULE)
    assert out.text == "Attendance is counted [S1]. The minimum is 75% [S1]."


def test_a_kept_sentence_never_loses_its_source():
    """The marker stood on the second sentence, and that one was removed."""
    out = check("The minimum attendance is 75%. Fees rise by 900 [S1].", RULE)
    assert out.text == "The minimum attendance is 75% [S1]."


def test_markers_after_the_full_stop_belong_to_their_sentence():
    assert check("The minimum attendance is 75%. [S1]", RULE).text == (
        "The minimum attendance is 75% [S1]."
    )


def test_what_was_dropped_is_told_to_the_staff():
    out = check("The fee is 500 and due on 3 May 2027 [S1].", RULE)
    (dropped,) = out.dropped
    assert dropped["numbers"] == [500]  # whole numbers: the API of the staff view
    assert dropped["missing"] == ["500", "2027-05-03"]


def test_a_source_that_does_not_exist_is_no_citation():
    assert check("Attendance is needed in every course [S9].", RULE).kept == 0


def test_a_number_from_another_source_moves_the_citation():
    out = check("The minimum attendance is 75% [S1].", "Fees are due in July.", RULE)
    assert (out.text, out.moved_citations) == ("The minimum attendance is 75% [S2].", 1)


def test_one_more_source_may_complete_the_citation():
    text = "The winter break runs from 22 December 2026 to 24 January 2027 [S1]."
    old, new = "Winter break: 22.12.2026 to 03.01.2027", "The winter break ends on 24 January 2027."
    assert check(text, old, "Fees are due.", new).text.endswith("[S1][S3].")
    assert check(text, old, "Fees are due.").kept == 0


def test_a_copied_sentence_cites_the_page_it_was_copied_from():
    first = "Participants submit the details to the authority at least a week in advance."
    second = "Students are required to submit the ODs latest by one week post the event."
    out = check("Students are required to submit the ODs latest by one week [S1].", first, second)
    assert out.text.endswith("[S2].")


# --- numbers and dates ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "source", "kept"),
    [
        ("Pay 1,00,000 as the fee [S1].", "a fee of 100000", 1),  # Indian digit grouping
        ("The fee is 90,000 [S1].", "a fee of 100000", 0),
        ("It starts in AY 2027-28 [S1].", "from AY 2027-2028", 1),
        ("It is at 11:00 AM [S1].", "at 11 AM", 1),
        ("12 units ran for 3 years [S1].", "Twelve units ran for three years.", 1),
        ("12 units ran for 4 years [S1].", "Twelve units ran for three years.", 0),
        ("The grade is 9.1 [S1].", "Section 9, page 1: the grade is 8.4.", 0),
        ("It is on 7th December [S1].", "from 07th December", 1),
        ("It is closed on 3 November [S1].", "closed on 03.11.2026", 1),
        ("It is closed on 3 December [S1].", "closed on 03.11.2026", 0),  # right day, wrong month
        ("It is closed on 3 November 2027 [S1].", "closed on 03.11.2026", 0),  # wrong year
        ("Exams run 4 January 2027 to 19 January 2027 [S1].", "Exams: 4th to 19th January 2027", 1),
        ("Children's Day is on 14 November [S1].", "November | 14 | Children's Day", 1),
    ],
)
def test_numbers_and_dates_must_stand_in_the_source(answer, source, kept):
    assert check(answer, source).kept == kept


def test_the_issue_date_of_a_circular_is_not_the_date_of_an_event():
    text = "The convocation will be held next month."
    assert check("The convocation is on 18 November 2026 [S1].", text).kept == 0
    assert check("The convocation is next month (circular of 18 Nov 2026) [S1].", text).kept == 1


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        ("Regular exams run from 4 January 2027 to 19 January 2027, 16 days [S1].", 1),
        ("Regular exams run from 4 January 2027 to 19 January 2027, 17 days [S1].", 0),
        # 19 is printed in the source, but not as a number of days
        ("Arrear exams run from 20 January 2027 to 23 January 2027, 19 days [S1].", 0),
        ("The exams last 16 days [S1].", 0),  # nobody can check it
    ],
)
def test_a_number_of_days_is_checked_by_code(answer, kept):
    assert check(answer, EXAMS).kept == kept


def test_a_number_of_days_in_a_table_column_is_printed():
    table = "Table columns: Month | Working days\nMarch | 19\nApril | 21"
    assert check("March has 19 working days [S1].", table).kept == 1
    assert check("March has 20 working days [S1].", table).kept == 0


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        ("You pay 500 - 200 = 300 [S1].", 1),
        ("You pay 500 - 200 = 400 [S1].", 0),  # 400 is printed too: still a wrong sum
        ("The fee rose by 42,778.95 to 48,673.85 [S1].", 1),
        ("The fee rose by 42,878.95 to 48,673.85 [S1].", 0),
    ],
)
def test_sums_of_the_ai_are_worked_out_again(answer, kept):
    source = "Fee 500. Fine 200. Limit 400. The fee rose from 5,894.90 to 48,673.85."
    assert check(answer, source).kept == kept


def test_the_numbers_inside_a_calculation_are_checked_too():
    asked = "40 classes held, how many can I miss?"
    good = "You can miss {{calc: 40 - ceil(75% * 40)}} classes with 75% attendance [S1]."
    assert check(good, RULE, question=asked).kept == 1
    assert check(good.replace("75%", "65%"), RULE, question=asked).kept == 0
    assert check("You can miss {{calc: import os}} classes [S1].", RULE).kept == 0


def test_a_number_of_the_question_proves_nothing_alone():
    asked = "Is 65% attendance enough?"
    assert check("Yes, 65% attendance is enough [S1].", RULE, question=asked).kept == 0
    assert check("No, 65% is below the required 75% [S1].", RULE, question=asked).kept == 1


def test_wrong_dates_of_the_student_may_be_denied_but_not_stated():
    asked = "The arrear exams are 25 to 28 January, right?"
    text = "The arrear exams run 20 January 2027 to 23 January 2027, not 25-28 January 2027 [S1]."
    assert check(text, EXAMS, question=asked).kept == 1
    assert check(text, EXAMS, question="When are the arrear exams?").kept == 0
    assert check(text.replace(", not", " or"), EXAMS, question=asked).kept == 0


@pytest.mark.parametrize(("day", "kept"), [(6, 1), (9, 0)])
def test_the_asked_day_may_lie_inside_a_printed_period(day, kept):
    asked = f"Is there a class on {day} October 2026?"
    text = f"On {day} October 2026 the mid exams take place (05.10.2026 to 08.10.2026) [S1]."
    assert check(text, "Mid Exams | 05.10.2026 08.10.2026", question=asked).kept == kept


def test_dates_that_askdesk_resolved_need_no_source():
    text = "Today is 7 December 2026, and your exams start on 04 January 2027 [S1]."
    assert check(text, EXAMS).kept == 0
    assert check(text, EXAMS, trusted="2026-12-07 (Monday)").kept == 1


def test_a_sentence_about_something_else_is_dropped():
    text = "Laptops with coloured covers are forbidden inside libraries [S1]."
    assert check(text, RULE).kept == 0


# --- lists, tables, headings ------------------------------------------------------------------


def test_one_wrong_line_does_not_delete_the_list():
    text = (
        "The exams are:\n- First semester: 04.01.2027 to 19.01.2027 [S1]\n"
        "- Third semester: 05.01.2027 to 19.01.2027 [S1]\n- Arrears: 20.01.2027 [S1]"
    )
    out = check(text, EXAMS)
    assert out.text.startswith("The exams are:\n- First semester")
    assert "Third" not in out.text and "Arrears" in out.text


def test_one_citation_at_the_end_covers_the_list():
    text = "It can be used for:\n- field data\n- chemicals\n- sensors [S1]"
    assert check(text, "field data, chemicals, sensors").text == (
        "It can be used for:\n- field data [S1]\n- chemicals [S1]\n- sensors [S1]"
    )


def test_a_table_becomes_a_list_checked_row_by_row():
    text = (
        "| Type | Start | End |\n|---|---|---|\n| Regular | 04.01.2027 | 19.01.2027 |\n"
        "| Arrear | 20.01.2027 | 24.01.2027 |\n\nSource: [S1]"
    )
    assert check(text, EXAMS).text == "- Regular: Start: 04.01.2027, End: 19.01.2027 [S1]"


def test_a_heading_needs_a_good_line_below_it():
    good = "**Regular exams**\n- First semester: 04.01.2027 [S1]"
    assert check(good, EXAMS).text == good
    assert check("**Regular exams**\n- First semester: 05.05.2027 [S1]", EXAMS).text == ""
    assert "2031" not in check("**Exams in 2031**\n- First: 04.01.2027 [S1]", EXAMS).text


# --- "Not in the documents" -------------------------------------------------------------------


def test_missing_parts_are_kept_and_named():
    text = (
        "The minimum attendance is 75% [S1].\n- **Lab courses**: Not in the documents: the limit.\n"
        "**Not in the documents:** <the fee> [S1]"
    )
    out = check(text, RULE)
    assert missing_parts(out.text) == ["Lab courses: the limit", "the fee"]
    assert out.kept == 1 and "<" not in out.text


def test_only_missing_parts_are_no_answer():
    for text in ("Not in the documents: the fee [S1]", "Not in the documents: [S1] [S2]"):
        out = check(text, RULE)
        assert (out.kept, out.dropped) == (0, [])


def test_abbreviations_do_not_split_sentences():
    assert split_sentences("The B.Sc. Mathematics course ends [S2]. The B. Tech starts [S1].") == [
        "The B.Sc. Mathematics course ends [S2].",
        "The B. Tech starts [S1].",
    ]


# --- D102: rows of several sources, groups of another row, conclusions ------------------------

ODD = "Odd Term\nTable columns: No. | Details | Date\n4. | Start of Classes | 03.08.2026"
ODD_2 = "Odd Term\nTable columns: No. | Details | Date\n17. | Last Day of Teaching | 30.11.2026"
EVEN = "Even Term\nTable columns: No. | Details | Date\n18. | Last Day of Teaching | 20.05.2027"
FAIR = (
    "Events\nTable columns: Event | Office | Date\n"
    "Robot Day | Department of Physics | 17.12.2026 to 18.12.2026\n"
    "Quiz Night | Department of Physics | 04.01.2027\n"
    "Book Fair | Central Library Office | 05.01.2027\n"
    "Poem Day | Central Library Office | 09.01.2027"
)


def test_a_sentence_with_rows_of_two_sources_gets_both_markers():
    text = "In the odd term classes start on 3 August 2026 and the last teaching day is {} [S1]."
    good = check(text.format("30 November 2026"), ODD, ODD_2, EVEN)
    assert good.text.endswith("30 November 2026 [S1][S2].")
    # the date of the other term is printed too, but under "Even Term"
    assert check(text.format("20 May 2027"), ODD, ODD_2, EVEN).kept == 0
    assert check(text.format("21 May 2027"), ODD, ODD_2, EVEN).kept == 0


def test_a_date_of_the_other_table_is_refused_also_with_its_own_marker():
    text = "The last day of teaching of the {} term is 20 May 2027 [S2]."
    assert check(text.format("even"), ODD_2, EVEN).kept == 1
    assert reasons(check(text.format("odd"), ODD_2, EVEN)) == [("not_in_source", ["Even Term"])]
    # a table with another kind of heading says nothing about the term
    other = EVEN.replace("Even Term", "Holidays")
    assert check(text.format("odd"), ODD_2, other).kept == 1


def test_a_source_is_only_added_for_a_row_that_the_sentence_names():
    text = "The odd term has a sports week from 3 August 2026 to 30 November 2026 [S1]."
    assert check(text, ODD, ODD_2).kept == 0


def test_a_group_of_another_row_is_refused():
    right = "- Robot Day, Department of Physics, 17 December 2026 [S1]"
    wrong = "- Robot Day, Central Library Office, 17 December 2026 [S1]"
    assert check(right, FAIR).kept == 1
    assert reasons(check(wrong, FAIR)) == [("not_in_source", ["Central Library Office"])]
    denied = "No, the Central Library Office has no event on 17 December 2026 [S1]."
    assert check(denied, FAIR).kept == 1
    # without a date there is no row to compare with
    assert check("The Central Library Office has two events [S1].", FAIR).kept == 1


CUP = "Table columns: Event | Date\nStaff Cup | 31.12.2026 to 01.01.2026"


@pytest.mark.parametrize("gap", [" ", "\n", "\n\n"])
def test_a_conclusion_takes_the_source_of_the_sentence_before_it(gap):
    text = f"The Staff Cup is from 31.12.2026 to 01.01.2026 [S1].{gap}"
    asked = "Does the date range of the Staff Cup make chronological sense?"
    out = check(text + "No, the range is not chronological.", CUP, question=asked)
    assert out.text.endswith("No, the range is not chronological [S1].")


@pytest.mark.parametrize(
    "claim",
    [
        "So the hostel warden pays more.",  # a new topic
        "The staff range.",  # compares nothing
        "So the range is 45 days longer.",  # a new number
        "So the range ends before 5 January 2027.",  # a new date
    ],
)
def test_a_conclusion_with_something_new_is_dropped(claim):
    text = "The Staff Cup is from 31.12.2026 to 01.01.2026 [S1]. "
    out = check(text + claim, CUP, question="Is the date range right?")
    assert (out.kept, out.dropped_uncited) == (1, 1)


def test_a_conclusion_after_a_dropped_sentence_goes_too():
    out = check("The Staff Cup costs 900 [S1]. So the range is not right.", CUP, question="range")
    assert out.kept == 0


# --- D103: pages, headings, calculations --------------------------------------------------------


def test_the_page_of_a_cited_source_needs_no_other_proof():
    sources = {1: src(1, "The fair is on 3 March 2031.", page=9)}
    for right in ("The fair is on 3 March 2031 (page 9) [S1].", "Fair: 3 March 2031, p. 9 [S1]"):
        assert ground_answer(right, sources).kept == 1
    assert ground_answer("The fair is on 3 March 2031 (page 8) [S1].", sources).kept == 0


def test_a_list_of_names_is_no_list_of_headings():
    table = "Table columns: Occasion | Date\nChristmas | 25.12.2031\nNew Year | 01.01.2032"
    out = check("- Christmas [S1]\n- New Year [S1]", table)
    assert out.kept == 2


def test_a_calculation_takes_the_source_of_the_sentence_before():
    table = "Table columns: What | Date\nBreak | 01.06.2031 to 30.06.2031"
    fact = "The break is from 01.06.2031 to 30.06.2031 [S1]."
    assert check(f"{fact}\nTotal: {{{{days: 2031-06-01, 2031-06-30}}}}", table).kept == 2
    assert check(f"{fact}\nTotal: {{{{days: 2031-06-01, 2031-07-30}}}}", table).kept == 1


def test_a_bare_source_name_becomes_a_marker_only_when_it_is_one():
    from app.services.rag.citations.citations import with_brackets

    sources = {1: "The fair is on 3 March.", 3: "The result is on 6 May."}
    assert (
        with_brackets("6 May \u2013 S3, page 1 [S1]", sources) == "6 May \u2013 [S3], page 1 [S1]"
    )
    assert with_brackets("in S7 and [S1][S3]", sources) == "in S7 and [S1][S3]"
    rooms = {**sources, 1: "The exam is in room S3."}
    assert with_brackets("The exam is in room S3 [S1].", rooms) == "The exam is in room S3 [S1]."
