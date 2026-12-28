"""Citation checks and NOT_FOUND detection across stream pieces (SPEC E3, D6 decision)."""

import pytest

from app.services.rag.citations.citations import (
    NotFoundGate,
    check_citations,
    looks_not_found,
    new_valid_citations,
)

ALLOWED = {1, 2, 3}


def run_gate(pieces: list[str]) -> tuple[str, bool]:
    gate = NotFoundGate()
    shown = "".join(gate.feed(p) for p in pieces) + gate.finish()
    return shown, gate.not_found


@pytest.mark.parametrize(
    "pieces",
    [
        ["NOT_FOUND"],
        ["NOT", "_FO", "UND"],
        ["N", "O", "T", "_", "F", "O", "U", "N", "D"],
        ["\n\n", "NOT_", "FOUND", "."],
        ["**NOT", "_FOUND**"],
        ["NOT FOUND"],
        ["not_found"],
        ["NOT_FOUND", " The sources do not say."],
    ],
)
def test_not_found_is_detected_even_when_split(pieces):
    shown, not_found = run_gate(pieces)
    assert not_found is True
    assert shown == ""  # nothing of it ever reaches the screen


@pytest.mark.parametrize(
    ("pieces", "first_release_at"),
    [
        (["The", " exam", " is on Monday [S1]."], 0),
        (["No", "te: the exam [S1]."], 1),  # "No" could start NOT_FOUND, "Note" can't
        (["No", ",", " you can't [S1]."], 1),
        (["N", "ot", " all", " students [S1]."], 2),
    ],
)
def test_normal_answers_are_released_as_soon_as_possible(pieces, first_release_at):
    gate = NotFoundGate()
    outputs = [gate.feed(p) for p in pieces]
    assert all(o == "" for o in outputs[:first_release_at])
    assert outputs[first_release_at] != ""
    assert "".join(outputs) + gate.finish() == "".join(pieces)
    assert gate.not_found is False


def test_a_short_reply_held_to_the_end_is_released_by_finish():
    shown, not_found = run_gate(["No"])
    assert (shown, not_found) == ("No", False)


def test_empty_reply_is_not_marked_not_found_by_the_gate():
    assert run_gate([]) == ("", False)  # zero citations makes it not-found later


@pytest.mark.parametrize(
    ("text", "expected"),
    [("NOT_FOUND", True), ("  not found.", True), ("Nothing here", False), ("", False)],
)
def test_looks_not_found(text, expected):
    assert looks_not_found(text) is expected


def test_valid_citations_are_kept_in_order_of_first_use():
    check = check_citations("A [S2]. B [S1][S2]. C [S3].", ALLOWED)
    assert check.valid == [2, 1, 3]
    assert check.invalid == []
    assert check.text == "A [S2]. B [S1][S2]. C [S3]."


def test_invalid_markers_are_removed():
    check = check_citations("A [S9]. B [S1] [S0].", ALLOWED)
    assert check.valid == [1] and check.invalid == [9, 0]
    assert check.text == "A. B [S1]."


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        ("A [S1, S2].", "A [S1][S2]."),
        ("A [S1,S3].", "A [S1][S3]."),
        ("A [S1; S2].", "A [S1][S2]."),
        ("A [s2].", "A [S2]."),
        ("A [ S1 ].", "A [S1]."),
        ("A [S1, S7].", "A [S1]."),
        ("A [S1, 2].", "A [S1][S2]."),
    ],
)
def test_grouped_and_spaced_markers(text, clean):
    assert check_citations(text, ALLOWED).text == clean


def test_zero_valid_citations():
    assert check_citations("The exam is on Monday.", ALLOWED).has_citations is False
    assert check_citations("The exam is on Monday [S5].", ALLOWED).has_citations is False
    assert check_citations("Monday [S1].", ALLOWED).has_citations is True


def test_not_used_markers_like_source_text_are_ignored():
    check = check_citations("See (S1) and S2 and [Section 3].", ALLOWED)
    assert check.valid == [] and check.text == "See (S1) and S2 and [Section 3]."


def test_stray_not_found_word_is_removed_from_an_answer():
    assert check_citations("Monday [S1]. NOT_FOUND", ALLOWED).text == "Monday [S1]."


def test_new_citations_while_streaming():
    seen: set[int] = set()
    first = new_valid_citations("A [S2", ALLOWED, seen)  # marker not finished yet
    assert first == []
    found = new_valid_citations("A [S2]. B [S9][S1]", ALLOWED, seen)
    assert found == [2, 1]
    seen.update(found)
    assert new_valid_citations("A [S2]. B [S9][S1]. C [S1][S3]", ALLOWED, seen) == [3]


@pytest.mark.parametrize(
    ("pieces", "not_found"),
    [
        (["Not found in the 2026 list, but the 2027 list says 29 October [S1]."], False),
        (["Not ", "found", " in the", " circular; it says [S1]."], False),
        (["NOT_FOUNDATION day is 5 May [S1]."], False),
        (["Not found."], True),
        (["NOT_FOUND"], True),
        (["**Not found**"], True),
    ],
)
def test_not_found_only_as_the_token_or_the_whole_reply(pieces, not_found):
    # 9C C6: "Not found in ..." followed by cited sentences is an answer
    shown, found = run_gate(pieces)
    assert found is not_found
    assert (shown == "") is not_found


def test_full_width_brackets_are_the_same_marker():
    # 9G Groq chat check: gpt-oss-20b wrote "starts on 25 January 2027【S1】." Without this the
    # sentence had no marker, was dropped as uncited, and a right answer became "not found".
    check = check_citations(
        "Classes start on 25 January 2027【S1】. Fees by 10 Jan【S2, S9】.", {1, 2}
    )
    assert check.text == "Classes start on 25 January 2027[S1]. Fees by 10 Jan[S2]."
    assert check.valid == [1, 2] and check.invalid == [9]
    assert new_valid_citations("start 【S2】", {1, 2}, set()) == [2]


@pytest.mark.parametrize("gap", ["\u200b", "\u200c", "\u2060", "\ufeff", "\u202f", " "])
def test_an_invisible_character_inside_a_marker_is_ignored(gap):
    # D80: gpt-oss-120b wrote "[<U+200B>S3]"; the whole right answer was hidden from the student
    check = check_citations(f"The last day is 14 May 2027 [{gap}S3{gap}].", {3})
    assert (check.text, check.valid) == ("The last day is 14 May 2027 [S3].", [3])
    assert new_valid_citations(f"14 May 2027 [{gap}S3]", {3}, set()) == [3]


def test_invisible_characters_in_the_text_itself_stay():
    text = "\u0c15\u0c4d\u200c\u0c37 [S1]"  # Telugu: this one changes how the letters look
    assert check_citations(text, {1}).text == text


def test_a_date_written_with_spaces_gets_its_dots_back():
    # D80: gpt-oss-20b, the owner's question about Circular 14: the date check read no date
    check = check_citations("From **04\u202f01\u202f2027** to 19 01 2027 [S1].", {1})
    assert check.text == "From **04.01.2027** to 19.01.2027 [S1]."
    for text in ("rooms 45 13 2027 [S1]", "call 5 04 01 20271 [S1]", "2.04 01 2027 [S1]"):
        assert check_citations(text, {1}).text == text
