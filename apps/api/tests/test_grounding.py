"""Grounding check (owner's rule D): uncited sentences and numbers that are not in the cited
sources are dropped; nothing left -> not found. Examples come from the owner's 10-question run."""

import uuid

import pytest

from app.services.context import Source, make_label
from app.services.grounding import (
    ground_answer,
    move_markers_before_stop,
    numbers_in,
    split_sentences,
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


def test_the_cover_does_not_cross_paragraphs():
    text = "Exams are not postponed.\nThe 7th semester continues [S1]."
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
    assert ground_answer(text, SOURCES).text == "First fact [S2].\nSecond line of 2026 facts [S2]."
