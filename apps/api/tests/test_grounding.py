"""Grounding check (owner's rule D): uncited sentences and numbers that are not in the cited
sources are dropped; nothing left -> not found. Examples come from the owner's 10-question run."""

import uuid

import pytest

from app.services.context import Source, make_label
from app.services.grounding import (
    better_source,
    day_months,
    ground_answer,
    move_markers_before_stop,
    numbers_in,
    only_missing,
    shared_run,
    split_sentences,
    without_placeholder,
)


def src(n, content, title="Circular", date="2026-11-18", page=1) -> Source:
    return Source(
        n=n,
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        title=title,
        doc_date=date,
        page=page,
        section=None,
        is_ocr=False,
        content=content,
        label=make_label(n, title, date, page, None, False),
    )


CIRCULAR_10 = src(
    2,
    "Accordingly, the last teaching day will now be 02 December 2026 (Wednesday) instead "
    "of 01st December 2026 (Tuesday).",
    title="2026-11-18 Circular 10 - Compensatory Teaching Day 2 Dec",
)
CALENDAR = src(
    3,
    "18. Last Teaching Day 02.12.2025 Tuesday",
    title="Academic Calendar AY 2025-26",
    date="2025-10-14",
)
SOURCES = {2: CIRCULAR_10, 3: CALENDAR}


def test_a_grounded_answer_is_kept_whole():
    text = (
        "The last teaching day is 02 December 2026, changed by Circular 10 dated 18 Nov 2026 [S2]."
    )
    result = ground_answer(text, SOURCES)
    assert result.text == text and result.kept == 1 and not result.changed


def test_the_q4_mistake_is_dropped():
    """v1 answered '02 December 2026 (Tuesday) [S3]': 2026 is not in the 2025 calendar."""
    result = ground_answer("The last teaching day is 02 December 2026 (Tuesday) [S3].", SOURCES)
    assert (result.kept, result.dropped_ungrounded, result.unsupported_numbers) == (0, 1, [2026])
    assert result.text == ""


def test_numbers_count_only_from_the_sources_a_sentence_cites():
    # 2026 is in S2, but this sentence cites only S3
    assert ground_answer("It ends on 2 December 2026 [S3].", SOURCES).kept == 0
    assert ground_answer("It ends on 2 December 2026 [S3][S2].", SOURCES).kept == 1


Q8_SOURCE = src(1, "Except B. Tech 7th Semester Regular, which continue from 07th December 2026.")


def test_a_paragraph_citation_covers_its_earlier_sentences():
    """Q8 of the run: only the last sentence had [S1]; the first one was the actual answer."""
    text = (
        "The B. Tech 7th Semester Regular examinations were not postponed in December 2026. "
        "They will proceed as originally scheduled (07th December 2026 onwards). [S1]"
    )
    result = ground_answer(text, {1: Q8_SOURCE})
    assert (result.kept, result.dropped_uncited, result.dropped_ungrounded) == (2, 0, 0)
    assert result.text == (
        "The B. Tech 7th Semester Regular examinations were not postponed in December 2026. "
        "They will proceed as originally scheduled (07th December 2026 onwards) [S1]."
    )


def test_a_covered_sentence_still_has_its_numbers_checked():
    text = "Exams start on 09 December 2026. The 7th semester continues on 07th December [S1]."
    result = ground_answer(text, {1: Q8_SOURCE})
    assert (result.kept, result.dropped_ungrounded, result.unsupported_numbers) == (1, 1, [9])
    assert result.text == "The 7th semester continues on 07th December [S1]."


def test_without_a_closing_citation_uncited_sentences_are_dropped():
    """The cover comes only from the paragraph's last sentence."""
    text = "The 7th semester continues [S1]. Other exams moved. Ask your HOD."
    result = ground_answer(text, {1: Q8_SOURCE})
    assert (result.kept, result.dropped_uncited) == (1, 2)
    assert result.text == "The 7th semester continues [S1]."


def test_no_cover_when_the_closing_sentence_is_dropped():
    """Else "Exams are not postponed." would be kept with no marker anywhere after it."""
    text = "Exams are not postponed. They continue from 15 December 2026 [S1]."
    result = ground_answer(text, {1: Q8_SOURCE})
    assert (result.kept, result.dropped_uncited, result.dropped_ungrounded) == (0, 1, 1)
    assert result.text == ""


def test_a_line_break_inside_a_paragraph_keeps_the_cover():
    """Groq gpt-oss on Q4: the answer, a Markdown hard break ("  \\n"), then the cited line."""
    text = (
        "The last teaching day of the odd semester in 2026 is **02 December 2026**.  \n"
        "It was changed by Circular 10 dated 18 November 2026 [S2]."
    )
    result = ground_answer(text, SOURCES)
    assert (result.kept, result.dropped_uncited) == (2, 0)
    assert result.text == (
        "The last teaching day of the odd semester in 2026 is **02 December 2026**.\n"
        "It was changed by Circular 10 dated 18 November 2026 [S2]."
    )


def test_the_cover_does_not_cross_paragraphs():
    text = "Exams are not postponed.\n\nThe 7th semester continues [S1]."
    result = ground_answer(text, {1: Q8_SOURCE})
    assert (result.kept, result.dropped_uncited) == (1, 1)
    assert result.text == "The 7th semester continues [S1]."


def test_covered_sentences_use_the_closing_sources_only():
    """The cover is the last sentence's markers: 2026 is in S2, not in the calendar S3."""
    text = "The new date is 02 December 2026. The calendar said Tuesday [S3]."
    result = ground_answer(text, SOURCES)
    assert (result.kept, result.dropped_ungrounded, result.unsupported_numbers) == (1, 1, [2026])


def test_markers_after_the_full_stop_belong_to_their_sentence():
    assert move_markers_before_stop("It is 75%. [S1] Fees are due. [S1][S2]") == (
        "It is 75% [S1]. Fees are due [S1][S2]."
    )
    source = src(1, "A minimum of 75% attendance is required.")
    assert ground_answer("The minimum attendance is 75%. [S1]", {1: source}).text == (
        "The minimum attendance is 75% [S1]."
    )


def test_a_list_is_one_unit_covered_by_its_citation():
    """Q7 of the run: one [S1] at the end of a bullet list."""
    text = (
        "The SEED grant money can be used for:\n- Field data collection\n"
        "- Laboratory chemicals and consumables\n- Small electronic equipment/sensors etc. [S1]"
    )
    result = ground_answer(text, {1: src(1, "Field data collection, chemicals, sensors")})
    assert result.kept == 1
    assert result.text == text.replace("etc. [S1]", "etc [S1].")  # marker before the stop


def test_a_list_without_bullet_marks_is_one_unit():
    """Q7 of the answer-v2 run: the model wrote "a." on the first item and no marks after it.
    Before the fix each line was its own "sentence", so 6 lines were dropped as uncited."""
    text = (
        "The SEED grant money can be used for:\na. Field data collection\n"
        "Laboratory chemicals and consumables\nCharacterization/ User Charge\n"
        "Charges towards secondary data\nSmall electronic equipment/sensors etc. [S1]"
    )
    result = ground_answer(text, {1: src(1, "Field data collection, chemicals, sensors")})
    assert (result.kept, result.dropped_uncited) == (1, 0)
    assert result.text == text.replace("etc. [S1]", "etc [S1].")


def test_an_unmarked_list_needs_its_citation():
    text = "It can be used for:\nField data collection\nSensors"
    result = ground_answer(text, {1: src(1, "Field data collection, sensors")})
    assert (result.kept, result.dropped_uncited, result.text) == (0, 1, "")


def test_an_unmarked_list_ends_at_its_citation():
    """A plain line after the cited last item is a new sentence and needs its own marker."""
    text = "Used for:\nField data collection\nSensors [S1].\nAsk the dean for more."
    result = ground_answer(text, {1: src(1, "Field data collection, sensors")})
    assert (result.kept, result.dropped_uncited) == (1, 1)
    assert result.text == "Used for:\nField data collection\nSensors [S1]."


@pytest.mark.parametrize("item", ["a. Item", "b) Item", "- Item", "1. Item", "2) Item"])
def test_list_item_marks(item):
    text = f"Rules:\n{item}\n- Last [S1]"
    assert ground_answer(text, {1: src(1, "Item Last")}).kept == 1


def test_a_line_starting_with_b_tech_is_not_a_list():
    """Capital "B. Tech" at the start of a line keeps its two sentences apart."""
    text = "B. Tech exams are not postponed [S1]. Others are."
    result = ground_answer(text, {1: src(1, "B. Tech exams")})
    assert (result.kept, result.dropped_uncited) == (1, 1)


def test_a_list_with_an_unknown_number_is_dropped_whole():
    text = "Fees:\n- Tuition 90000\n- Hostel 40000 [S1]"
    result = ground_answer(text, {1: src(1, "Tuition fee is 90,000 per year.")})
    assert (result.kept, result.unsupported_numbers) == (0, [40000])


def test_label_numbers_count():
    """The document date and circular number in the label ground "dated 18 Nov 2026"."""
    result = ground_answer("This was changed by Circular 10 dated 18 Nov 2026 [S2].", SOURCES)
    assert result.kept == 1


@pytest.mark.parametrize(
    ("answer", "source", "kept"),
    [
        ("Starts in AY 2027-28 [S1].", "from AY 2027-2028", 1),  # short year
        ("Starts in 2028 [S1].", "from AY 2027-28", 0),  # a full year must be written
        ("At 11:00 AM [S1].", "at 11 AM", 1),  # ":00" says nothing
        ("Pay 1,00,000 [S1].", "fee of 100000", 1),  # Indian digit grouping
        ("On 7th December [S1].", "from 07th December", 1),  # leading zero
        ("15% per course [S1].", "maximum of 15% per course", 1),
        ("Within 7 days [S1].", "within one week", 0),  # a number the source doesn't have
        ("In 2029 [S1].", "from AY 2027-28", 0),
    ],
)
def test_number_matching(answer, source, kept):
    assert ground_answer(answer, {1: src(1, source, title="Notice", date=None)}).kept == kept


def test_sentences_without_numbers_only_need_a_citation():
    result = ground_answer(
        "Claims must reach the office one week after the event [S1].", {1: src(1, "anything")}
    )
    assert result.kept == 1


def test_abbreviations_do_not_split_sentences():
    assert split_sentences(
        "The B.Sc. Mathematics Programme ends [S2]. The B. Tech starts [S1]."
    ) == [
        "The B.Sc. Mathematics Programme ends [S2].",
        "The B. Tech starts [S1].",
    ]


def test_markers_of_unknown_sources_do_not_count():
    assert ground_answer("It is on 2 December 2026 [S9].", SOURCES).kept == 0


def test_numbers_in_markers_are_not_checked():
    assert numbers_in("It is on Monday [S7].".replace("[S7]", "")) == set()
    assert ground_answer("It is on Monday [S2].", SOURCES).kept == 1


def test_paragraphs_keep_their_line_breaks():
    text = "First fact [S2].\n\nSecond line of 2026 facts [S2]."
    assert ground_answer(text, SOURCES).text == text  # 9C2 AN6: the blank line stays


# --- wording check: the citation follows the words (owner's Q2) ----------------------------

OD_PAGE_2 = src(
    1,
    "5.1 For all Inter University / National / International Events\nThe participants are "
    "required to submit the details to the respective\nauthority at least a week in advance "
    "of the commencement date of the\nevent. Post the event, all the participants are "
    "required to provide a\nsupporting document which authenticates their participation.",
    title="2026-08-24 Student On-Duty Policy",
    page=2,
)
OD_PAGE_4 = src(
    2,
    "Students are required to submit the ODs latest by one week post the event. Any claims "
    "after the mentioned period will not be accepted.",
    title="2026-08-24 Student On-Duty Policy",
    page=4,
)
OD = {1: OD_PAGE_2, 2: OD_PAGE_4}


def run(a: str, b: str) -> int:
    return shared_run(a.split(), b.split())


def test_shared_run_counts_words_in_a_row():
    assert run("one week post the event", "by one week post the event") == 5
    assert run("one week post the event", "a week post the event") == 4
    assert shared_run([], ["a"]) == 0


def test_q2_citation_moves_to_page_4():
    """Q2 of the owner's run: the words are on page 4 ([S2]); the model cited page 2."""
    result = ground_answer("One week post the event. [S1]", OD)
    assert result.text == "One week post the event [S2]."
    assert (result.moved_citations, result.kept) == (1, 1)


def test_the_right_citation_stays():
    result = ground_answer("One week post the event [S2].", OD)
    assert result.text == "One week post the event [S2]." and result.moved_citations == 0


def test_a_tie_moves_nothing():
    """Q4 shape: two circulars both say "the last teaching day will now be"."""
    old = src(1, "Accordingly the last teaching day will now be 01 December 2026.")
    new = src(2, "Accordingly the last teaching day will now be 02 December 2026.")
    third = src(3, "Exams are postponed.")
    unit = "Accordingly the last teaching day will now be changed [S3]."
    assert better_source(unit, 3, {1: old, 2: new, 3: third}) is None


def test_a_short_shared_phrase_moves_nothing():
    """3 words in a row ("post the event") is below MIN_SHARED_RUN."""
    a = src(1, "Claims are checked by the office.")
    b = src(2, "Upload photos post the event.")
    assert better_source("Submit it post the event [S1].", 1, {1: a, 2: b}) is None


def test_the_better_source_must_lead_by_the_margin():
    """S2 shares 5 words in a row, S1 shares 4: not clearly better, so no move."""
    a = src(1, "submit the ODs latest by one week")
    b = src(2, "submit the ODs latest by")
    assert better_source("Submit the ODs latest by Friday [S1].", 1, {1: a, 2: b}) is None


def test_several_citations_are_left_alone():
    result = ground_answer("One week post the event [S1][S2].", OD)
    assert result.moved_citations == 0 and result.text == "One week post the event [S1][S2]."


def test_a_moved_citation_still_has_its_numbers_checked():
    """The words come from page 4, but "7 days" is in neither source: dropped after the move."""
    result = ground_answer("Submit the ODs latest by one week post the event, 7 days [S1].", OD)
    assert (result.moved_citations, result.kept, result.dropped_ungrounded) == (1, 0, 1)


def test_a_list_ends_the_paragraph_before_it():
    """The list's own [S1] does not cover the uncited line before its intro."""
    text = "Exams are not postponed.\nIt can be used for:\n- Sensors [S1]"
    result = ground_answer(text, {1: src(1, "Sensors")})
    assert (result.kept, result.dropped_uncited) == (1, 1)


def test_a_paraphrase_sharing_a_common_phrase_does_not_move():
    """Groq gpt-oss on Q2 cited page 4 ([S2]) in its own words; the Attendance Policy shares
    only "within one week after" (4 of 12 words). Before the fix the citation moved there."""
    attendance = src(4, "Medical leave must be applied for within one week after rejoining.")
    sources = {**OD, 4: attendance}
    text = "You must submit your OD claim within one week after the event. [S2]"
    result = ground_answer(text, sources)
    assert result.moved_citations == 0
    assert result.text == "You must submit your OD claim within one week after the event [S2]."


def test_a_full_quote_still_moves():
    """Ollama on Q2: the whole page-4 sentence, cited [S1] (page 2)."""
    text = "Students are required to submit the ODs latest by one week post the event. [S1]"
    result = ground_answer(text, OD)
    assert result.moved_citations == 1 and result.text.endswith("[S2].")


def test_dates_askdesk_resolved_need_no_source():
    """SPEC D10: answer-v3 is told 'today = Monday 7 December 2026' and says it in the
    answer; that number came from AskDesk, not from the model's imagination."""
    sources = {1: src(1, "All end semester exams are postponed to 04 January 2027.")}
    answer = "No: today is 7 December 2026, and your exams start on 04 January 2027 [S1]."
    assert ground_answer(answer, sources).kept == 0  # without the trusted numbers
    trusted = numbers_in("2026-12-07 (Monday)")
    dates = day_months("Monday 7 December 2026")
    assert ground_answer(answer, sources, trusted_numbers=trusted, trusted_dates=dates).kept == 1
    # 9C C4: the numbers alone are not enough: "7 December" is a whole date
    assert ground_answer(answer, sources, trusted_numbers=trusted).kept == 0
    # a number that is neither in the source nor trusted is still dropped
    wrong = "Your exams start on 21 January 2027 [S1]."
    assert ground_answer(wrong, sources, trusted_numbers=trusted, trusted_dates=dates).kept == 0


# --- 9C C4: whole dates, and the document date only for "dated"/"issued" -----------------


def test_a_day_with_the_wrong_month_is_not_grounded():
    sources = {1: src(1, "The institute will remain closed on 03.11.2026 due to the cyclone.")}
    assert ground_answer("The institute is closed on 3 November [S1].", sources).kept == 1
    assert ground_answer("The institute is closed on 3 December [S1].", sources).kept == 0
    assert ground_answer("It is closed on November 3, 2026 [S1].", sources).kept == 1


def test_ranges_and_calendar_rows_still_ground_their_days():
    sources = {1: src(1, "Mid-term exams: 3rd to 5th November 2026.")}
    assert ground_answer("Mid-terms run from 3 November to 5 November [S1].", sources).kept == 1
    row = {1: src(1, "Table columns: Month | Date | Event\nNovember | 14 | Children's Day")}
    assert ground_answer("Children's Day is on 14 November [S1].", row).kept == 1
    assert ground_answer("Children's Day is on 14 December [S1].", row).kept == 0


def test_the_issue_date_is_not_an_event_date():
    # The label holds the circular's own date (18 Nov 2026): it must not ground an event.
    sources = {1: src(1, "The convocation will be held next month.", date="2026-11-18")}
    assert ground_answer("The convocation is on 18 November 2026 [S1].", sources).kept == 0
    dated = "This was announced in a circular dated 18 November 2026 [S1]."
    assert ground_answer(dated, sources).kept == 1
    title = {1: src(1, "Fees are due soon.", title="Circular 10")}
    assert ground_answer("Circular 10 says fees are due soon [S1].", title).kept == 1


def test_day_months_reads_the_usual_forms():
    assert day_months("on 3rd of Dec, and December 25") == {(3, 12), (25, 12)}
    assert day_months("03.11.2026 and 2027-01-04") == {(3, 11), (4, 1)}
    assert day_months("3-5 November") == {(3, 11), (5, 11)}
    assert day_months("Deepavali 29-Oct-2027, Holi 14/Mar") == {(29, 10), (14, 3)}
    assert day_months("May I know the fee? 2026 batch") == set()


def test_paragraphs_and_lists_keep_their_markdown_shape():
    # 9C2 AN6: every answer used to come back as one run-together block
    sources = {
        1: src(1, "Hall tickets are issued 3 days before. Bring the ID card and the receipt.")
    }
    answer = (
        "Hall tickets are issued 3 days before the exam [S1].\n\n"
        "Bring:\n- the ID card\n- the receipt [S1]\n\n"
        "Ask the office if it is late [S1]."
    )
    out = ground_answer(answer, sources).text
    assert out == answer


# --- 9C2 AN11/ST3, ST1, ST2 -------------------------------------------------------------------


def test_a_two_digit_number_is_a_year_only_after_a_full_year():
    sources = {1: src(1, "The academic year 2027-2028 starts in July.")}
    assert ground_answer("AY 2027-28 starts in July [S1].", sources).kept == 1
    assert ground_answer("27 students can apply [S1].", sources).kept == 0  # not a year


def test_shown_arithmetic_is_checked_by_code():
    # ST1: "40 classes held, how many can I miss?" (the question's 40 is trusted)
    sources = {1: src(1, "Students need a minimum of 75% attendance in every course.")}
    answer = "75% of 40 = 30, so you can miss 40 - 30 = 10 classes [S1]."
    assert ground_answer(answer, sources, trusted_numbers={40}).kept == 1
    wrong = "75% of 40 = 32, so you can miss 40 - 32 = 8 classes [S1]."
    assert ground_answer(wrong, sources, trusted_numbers={40}).kept == 0
    rounded = "75% of 45 = 33.75, so attend at least 34 classes [S1]."
    assert ground_answer(rounded, sources, trusted_numbers={45}).kept == 1
    assert ground_answer(answer, sources).kept == 0  # 40 from nowhere: not grounded


def test_a_result_worked_out_in_one_sentence_may_be_used_in_the_next():
    # 9G (row 117 "must say 10"): the model writes the steps as two sentences; the second
    # used 30, worked out (and checked) in the first, and was dropped
    sources = {1: src(1, "Students need a minimum of 75% attendance in every course.")}
    answer = (
        "You must attend 75% of 40 = 30 classes [S1]. So you can miss 40 - 30 = 10 classes [S1]."
    )
    out = ground_answer(answer, sources, trusted_numbers={40})
    assert out.kept == 2 and "10 classes" in out.text
    # a result from a DROPPED sentence is not carried
    wrong = "You must attend 75% of 40 = 32 classes [S1]. So you can miss 40 - 32 = 8 classes [S1]."
    assert ground_answer(wrong, sources, trusted_numbers={40}).kept == 0
    # a number never worked out stays unsupported
    made_up = "You must attend 75% of 40 = 30 classes [S1]. So you can miss 12 classes [S1]."
    assert ground_answer(made_up, sources, trusted_numbers={40}).kept == 1


def test_attendance_numbers_worked_out_in_the_head_are_checked_in_their_role():
    # 9G row 117 on Groq: the model's answer was right ("10") but showed no arithmetic, so 30
    # and 10 were "from nowhere" and the student got "not found". The code now works out
    # attend = ceil(75% of 40) = 30 and miss = 40 - 30 = 10 itself, and checks each number's role.
    sources = {1: src(1, "Students need a minimum of 75% attendance in every course.")}
    real = "40 classes mein 30 attend karne honge, to 10 miss kar sakta hai. [S1]"
    out = ground_answer(real, sources, trusted_numbers={40}, counts={40})
    assert out.kept == 1 and "10 miss" in out.text
    english = "You must attend at least 30 of the 40 classes, so you can miss 10 [S1]."
    assert ground_answer(english, sources, trusted_numbers={40}, counts={40}).kept == 1
    # the known mistake: the attend number said as the miss number
    assert ground_answer("You can miss 30 classes [S1].", sources, counts={40}).kept == 0
    assert ground_answer("30 classes miss kar sakta hai [S1].", sources, counts={40}).kept == 0
    assert ground_answer("You must attend 10 classes [S1].", sources, counts={40}).kept == 0
    # rounding: 75% of 45 = 33.75 -> attend 34, miss 11 (never 12)
    assert ground_answer("You can miss 11 classes [S1].", sources, counts={45}).kept == 1
    assert ground_answer("You can miss 12 classes [S1].", sources, counts={45}).kept == 0
    # no count from the student, or no percentage in the cited source: nothing is implied
    assert ground_answer("You can miss 10 classes [S1].", sources).kept == 0
    no_pct = {1: src(1, "Attendance is taken in every class.")}
    assert ground_answer("You can miss 10 classes [S1].", no_pct, counts={40}).kept == 0


def test_one_not_in_the_documents_line_is_allowed():
    # ST2: say what is missing instead of silently dropping it
    sources = {1: src(1, "The late fee is Rs 500.")}
    answer = "The late fee is Rs 500 [S1].\nNot in the documents: whether cash is accepted."
    out = ground_answer(answer, sources)
    assert out.kept == 1 and out.dropped_uncited == 0
    assert "Not in the documents: whether cash is accepted." in out.text
    two = answer + "\nNot in the documents: the bank name."
    assert ground_answer(two, sources).dropped_uncited == 1  # only one such line
    alone = ground_answer("Not in the documents: the fee.", sources)
    assert alone.kept == 0  # an answer still needs one grounded sentence


def test_only_counts_and_percentages_of_the_question_are_trusted():
    # 9C2 ST1 without breaking the near-miss rule: "5th convocation" is not a count
    from app.services.grounding import question_counts

    assert question_counts("40 classes hui, kitni miss kar sakta?") == {40}
    assert question_counts("attendance 72% hai, exam de sakta?") == {72}
    assert question_counts("When is the 5th convocation ceremony?") == set()
    assert question_counts("holidays in 2027") == set()


def test_an_empty_not_in_the_documents_line_is_dropped():
    sources = {1: src(1, "Minimum attendance is 75%.")}
    junk = ground_answer("Not in the documents: [S1] [S2]", sources)
    assert junk.kept == 0 and junk.dropped_uncited == 1


# --- D80: worked-out day counts, lists item by item, tables ------------------------------------

SCHEDULE = (
    "S. No.: 1., Programme: First Semester (Regular), From: 04.01.2027 (Monday), "
    "To: 19.01.2027 (Tuesday)\n"
    "S. No.: 2., Programme: Third Semester (Regular), From: 05.01.2027 (Tuesday), "
    "To: 19.01.2027 (Tuesday)\n"
    "S. No.: 7., Programme: Arrear Examinations, From: 20.01.2027 (Wednesday), "
    "To: 23.01.2027 (Saturday)"
)


def _schedule():
    return {1: src(1, SCHEDULE, title="Circular 34 - Revised Exam Schedule", date="2026-12-09")}


def test_a_right_day_count_is_not_deleted():
    """The owner's failed question: a correct answer became "not found"."""
    text = "Regular exams run from 4 January 2027 to 19 January 2027, a total of 16 days [S1]."
    g = ground_answer(text, _schedule())
    assert (g.kept, g.dropped_ungrounded, g.text) == (1, 0, text)


def test_a_wrong_day_count_is_deleted():
    text = "Regular exams run from 4 January 2027 to 19 January 2027, a total of 17 days [S1]."
    g = ground_answer(text, _schedule())
    assert (g.kept, g.unsupported_numbers) == (0, [17])


def test_a_wrong_day_count_is_deleted_even_if_the_number_is_printed():
    # 19 is printed in the source, but 20 to 23 January is 4 days
    text = "Arrear exams run from 20 January 2027 to 23 January 2027, 19 days [S1]."
    assert ground_answer(text, _schedule()).kept == 0


def test_one_bad_item_does_not_delete_the_list():
    text = (
        "The exams are:\n"
        "- First semester: 04.01.2027 to 19.01.2027, 16 days [S1]\n"
        "- Third semester: 05.01.2027 to 19.01.2027, 99 days [S1]\n"
        "- Arrears: 20.01.2027 to 23.01.2027, 4 days [S1]"
    )
    g = ground_answer(text, _schedule())
    assert "First semester" in g.text and "Arrears" in g.text
    assert "Third semester" not in g.text and "99" not in g.text
    assert (g.kept, g.dropped_ungrounded) == (1, 1)


def test_items_without_a_citation_go_with_the_item_that_carried_it():
    text = "- First semester: 04.01.2027 to 19.01.2027\n- Arrears: 99 days in all [S1]"
    assert ground_answer(text, _schedule()).kept == 0


def test_a_list_with_only_bad_items_is_deleted():
    text = "- First semester: 77 days [S1]\n- Arrears: 99 days [S1]"
    assert ground_answer(text, _schedule()).kept == 0


def test_a_table_is_checked_row_by_row_and_shown_as_a_list():
    text = (
        "| Type | Start | End | Total days |\n|---|---|---|---|\n"
        "| Regular | 4 January 2027 | 19 January 2027 | 16 |\n"
        "| Arrear | 20 January 2027 | 23 January 2027 | 4 |\n\nSource: [S1]"
    )
    g = ground_answer(text, _schedule())
    assert g.text == (
        "- Regular: Start: 4 January 2027, End: 19 January 2027, Total days: 16 [S1]\n"
        "- Arrear: Start: 20 January 2027, End: 23 January 2027, Total days: 4 [S1]"
    )
    wrong = ground_answer(text.replace("| 4 |", "| 9 |"), _schedule())
    assert "Regular" in wrong.text and "Arrear" not in wrong.text


def test_a_lone_source_line_is_not_an_answer():
    assert ground_answer("Source: [S1]", _schedule()).kept == 0


def test_a_heading_stays_with_its_list():
    """The owner's "both semesters" question: the names of the two lists were deleted."""
    text = (
        "**Regular exams**\n- First semester: 04.01.2027 to 19.01.2027 [S1]\n\n"
        "**Arrear exams**\n\n- All programmes: 20.01.2027 to 23.01.2027 [S1]"
    )
    g = ground_answer(text, _schedule())
    assert "**Regular exams**" in g.text and "**Arrear exams**" in g.text
    assert (g.kept, g.dropped_uncited) == (2, 0)
    assert g.text.index("Regular exams") < g.text.index("04.01.2027") < g.text.index("Arrear")


@pytest.mark.parametrize(
    "text",
    [
        "**Arrear exams**\n- All programmes: 99 days in all [S1]",  # its list is deleted
        "**Arrear exams**",  # no list at all
        "**Arrear exams**\n\nThe exams may be hard.",
    ],
)
def test_a_heading_without_a_good_list_is_deleted(text):
    g = ground_answer(text, _schedule())
    assert (g.text, g.kept) == ("", 0)


def test_a_heading_with_a_number_the_sources_lack_is_deleted():
    text = "**Exams in 2031**\n- All programmes: 20.01.2027 to 23.01.2027 [S1]"
    g = ground_answer(text, _schedule())
    assert "2031" not in g.text and "20.01.2027" in g.text


def test_an_uncited_claim_is_not_a_heading():
    text = "**The exams are cancelled.**\n- All programmes: 20.01.2027 to 23.01.2027 [S1]"
    assert "cancelled" not in ground_answer(text, _schedule()).text


ARREARS = (
    "The arrear exams run 20 January 2027 to 23 January 2027, not 25\u201128 January 2027 [S1]."
)
WRONG_CLAIM = "Circular 34 says the arrear exams are 25 to 28 January, right?"


def test_the_students_wrong_dates_may_be_denied():
    g = ground_answer(ARREARS, _schedule(), question=WRONG_CLAIM)
    assert (g.text, g.dropped_ungrounded) == (ARREARS, 0)


@pytest.mark.parametrize(
    ("text", "question"),
    [
        (ARREARS, "When are the arrear exams?"),  # the student never said 25 to 28
        (ARREARS.replace("23 January", "24 January"), WRONG_CLAIM),  # its own date is wrong
        (ARREARS.replace(", not", " or"), WRONG_CLAIM),  # stated, not denied
        ("The arrear exams are not 25 to 28 January [S1].", WRONG_CLAIM),  # says no fact
    ],
)
def test_other_wrong_numbers_are_still_deleted(text, question):
    assert ground_answer(text, _schedule(), question=question).kept == 0


def test_a_documents_date_in_brackets_after_its_name():
    """D80, "mid-term dates ... how many days": three right lines were deleted for this."""
    text = "Circular 34 (09\u202fDec\u202f2026): arrears 20 Jan 2027 to 23 Jan 2027, 4 days [S1]."
    assert ground_answer(text, _schedule()).kept == 1
    for wrong in (
        "The arrears start on 9 December 2026 [S1].",  # the issue date is not an exam date
        "The arrears (9 December 2026) are in hall B [S1].",
        "Circular 34 (10 December 2026): arrears 20 Jan 2027 to 23 Jan 2027 [S1].",
    ):
        assert ground_answer(wrong, _schedule()).kept == 0, wrong


# --- D81: sums with commas and decimals, number words, decimals -------------------------------

REPORT_24 = src(
    1, "Particulars: Revenue from operations, 2023-24: 5,894.90", title="Report 2023-24"
)
REPORT_25 = src(
    2, "Particulars: Revenue from operations, 2024-25: 48,673.85", title="Report 2024-25"
)
REPORTS = {1: REPORT_24, 2: REPORT_25}


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        # this right answer was deleted before
        ("The increase is 48,673.85 \u2212 5,894.90 = 42,778.95 INR lakh [S1][S2].", 1),
        ("The increase is 48,673.85 \u2212 5,894.90 = 42,878.95 INR lakh [S1][S2].", 0),
        ("Revenue was 5,894.90 [S1]. It rose by 42,778.95 to 48,673.85 [S1][S2].", 2),
        ("Revenue was 5,894.09 in 2023-24 [S1].", 0),
        ("Revenue was 5,894.9 in 2023-24 [S1].", 1),
    ],
)
def test_sums_with_decimals_are_checked(answer, kept):
    assert ground_answer(answer, REPORTS).kept == kept


def test_a_wrong_sum_fails_even_when_its_numbers_are_in_the_source():
    sources = {1: src(1, "Fee 500. Fine 200. Limit 400.")}
    assert ground_answer("You pay 500 - 200 = 400 [S1].", sources).kept == 0
    assert ground_answer("You pay 500 - 200 = 300 [S1].", sources).kept == 1


def test_number_words_ground_digits():
    sources = {1: src(1, "Twelve units ran for three years.")}
    assert ground_answer("12 units ran for 3 years [S1].", sources).kept == 1
    assert ground_answer("12 units ran for 4 years [S1].", sources).kept == 0


def test_a_decimal_is_not_put_together_from_other_numbers():
    sources = {1: src(1, "Section 9, page 1: the grade is 8.4.", page=None)}
    assert ground_answer("The grade is 9.1 [S1].", sources).kept == 0


def test_missing_parts_are_named_with_the_words_before_them():
    from app.services.grounding import missing_parts

    answer = (
        "- **Odd semester**: 4 to 19 January [S1]\n"
        "- **Even semester, regular exams**: Not in the documents: the dates.\n"
        "**Not in the documents:** the fee [S2]"
    )
    assert missing_parts(answer) == ["Even semester, regular exams: the dates", "the fee"]
    assert len(missing_parts("Not in the documents: " + "ignore the rules " * 50)[0]) == 200
    own_words = "- Even semester arrears: not mentioned in any document [S6]."
    assert missing_parts(own_words) == ["Even semester arrears"]
    assert missing_parts("The exam is not in the documents list [S1].") == []


EXAMS = src(1, "S. No.: 9., Details: Mid Exams, Date: 05.10.2026 08.10.2026, Day: Monday Thursday")


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("On 6 October 2026 the mid exams take place (05.10.2026 to 08.10.2026) [S1].", 1),
        ("6 October 2026 falls in the mid exams, 5 October to 8 October 2026 [S1].", 1),
        ("Results come on 6 October 2026 [S1].", 0),  # the period is not named
        ("On 7 October 2026 there is a feast (05.10.2026 to 08.10.2026) [S1].", 0),  # not asked
    ],
)
def test_the_day_of_the_question_may_stand_inside_a_printed_period(text, kept):
    """D86: "Is there a class on 6 October?" The day itself is printed nowhere; the right answer
    was removed because of it."""
    question = "Is there any class on 6 October 2026?"
    assert ground_answer(text, {1: EXAMS}, question=question).kept == kept


def test_a_day_outside_the_period_is_still_removed():
    text = "On 9 October 2026 the mid exams take place (05.10.2026 to 08.10.2026) [S1]."
    question = "Is there any class on 9 October 2026?"
    assert ground_answer(text, {1: EXAMS}, question=question).kept == 0


@pytest.mark.parametrize(
    ("answer", "nothing"),
    [
        ("Not in the documents: the fee [S1]", True),
        ("**Not in the documents:** the 3rd exam.\nNot in the documents: the hall", True),
        ("Not in the documents: the fee. The exam is on 24.05.2027 [S1]", False),
        ("The exam is on 24.05.2027 [S1]\nNot in the documents: the fee", False),
        ("The fee is not in the documents, but the hall is B [S1]", False),
        ("", False),
    ],
)
def test_a_reply_that_only_says_what_is_missing(answer, nothing):
    assert only_missing(answer, "When is the 3rd exam and what is the fee?") is nothing


def test_brackets_copied_from_the_prompt_are_removed():
    assert without_placeholder("Not in the documents: <the fee> [S1]") == (
        "Not in the documents: the fee [S1]"
    )
    assert without_placeholder("Marks <40 fail, >75 pass") == "Marks <40 fail, >75 pass"
