"""D107: whole words after a line break, codes and left-out conditions in an answer, and an
honest word about what was not read. All texts here are made up."""

import uuid
from types import SimpleNamespace

import pytest

from app.providers.fakes import FakeEmbedder
from app.services.rag.context.coverage import (
    asks_for_every,
    doubtful_note,
    missed_note,
    pages_text,
    unread_note,
    word_to_find,
)
from app.services.rag.extraction.parsing import Block, _whole_words
from app.services.rag.generation.answer import not_covered
from app.services.rag.grounding.grounding import left_out_conditions
from app.services.rag.ingestion.ingest import _same_model
from tests.test_grounding import check, reasons, src
from tests.test_reading import make_doc, read, text, ws  # noqa: F401  (ws is a fixture)

# --- words broken at the end of a line --------------------------------------------------------


@pytest.mark.parametrize(
    ("elsewhere", "broken", "whole"),
    [
        ("engineering is taught", "The engi-\nneering branch", "The engineering branch"),
        ("engineering is taught", "Cell: engi- neering, Day: 4", "Cell: engineering, Day: 4"),
        ("the end-semester exam", "each end-\nsemester paper", "each end-semester paper"),
        ("", "a labora-\ntory hour", "a laboratory hour"),  # nowhere else, but a real line end
        ("", "the pre-\nregistration week", "the pre-registration week"),
        ("", "Stage I meeting- effective now", "Stage I meeting- effective now"),  # a dash
        ("midand", "the mid-\nand end-semester exams", "the mid-\nand end-semester exams"),
        ("", "10-\n20 days", "10-\n20 days"),
    ],
)
def test_a_word_broken_over_two_lines_is_whole_again(elsewhere, broken, whole):
    blocks = [Block(elsewhere, 1, None), Block(broken, 2, None)]
    assert _whole_words(blocks)[1].text == whole


def test_the_column_names_change_like_the_rows():
    row = Block("As- sessment: June", 1, None, False, True, "As- sessment", None)
    out = _whole_words([row, Block("The assessment.", 1, None)])[0]
    assert (out.text, out.table_header) == ("Assessment: June", "Assessment")


# --- the check of an answer -------------------------------------------------------------------

GRADES = "A student who misses the exam gets grade II. A student without a reason gets grade ZR."


def test_a_grade_that_no_source_has_is_dropped():
    out = check("Without a reason the student gets grade QD [S1].", GRADES)
    assert reasons(out) == [("not_in_source", ["QD"])]


def test_a_grade_from_another_source_brings_its_citation():
    out = check("A student who fails the course gets grade QF [S1].", GRADES,
                "A student who fails the course gets grade QF.")  # fmt: skip
    assert out.text == "A student who fails the course gets grade QF [S2]."


def test_markers_and_a_source_column_are_written_cleanly():
    out = check("Without a reason the grade is ZR. [S1], [S2]", GRADES, GRADES)
    assert out.text == "Without a reason the grade is ZR [S1], [S2]."
    table = "| Case | Grade | Source |\n|---|---|---|\n| No reason | ZR | [S1] |"
    assert check(table, GRADES).text == "- No reason: Grade: ZR [S1]"


def test_one_wrong_sentence_does_not_take_the_rest_of_its_list_line():
    line = "- Without a reason the grade is ZR. The fee is 900 rupees [S1]."
    out = check(line, GRADES)
    assert out.text == "- Without a reason the grade is ZR [S1]."
    assert reasons(out) == [("not_in_source", ["900"])]


@pytest.mark.parametrize(
    ("answer", "content", "question"),
    [
        ("The HOD signs the form [S1].", "The Head of the Department signs the form.", ""),
        ("You need an NOC for the form [S1].", "The form needs a letter.", "Do I need an NOC?"),
        ("The office opens at 9 AM and does NOT close early [S1].",
         "The office opens at 9 am and does not close early.", ""),
    ],
)  # fmt: skip
def test_known_short_forms_stay(answer, content, question):
    assert check(answer, content, question=question).kept == 1


RULE = "A student may register for at most 40 credits in one semester."
CHANGE = "However, final year students may take 50 credits with permission of the dean."


def test_a_condition_the_answer_left_out_is_quoted_with_its_source():
    sources = {1: src(1, f"{RULE} {CHANGE}")}
    said = "A student may register for at most 40 credits in one semester [S1]."
    assert left_out_conditions(said, sources) == [f'The document adds: "{CHANGE}" [S1]']
    both = f"{said} Final year students may take 50 credits with permission of the dean [S1]."
    assert left_out_conditions(both, sources) == []


def test_a_condition_of_another_rule_is_not_quoted():
    sources = {1: src(1, f"{RULE} The library opens at 8. {CHANGE}")}
    said = "A student may register for at most 40 credits in one semester [S1]."
    assert left_out_conditions(said, sources) == []


# --- what was not read ------------------------------------------------------------------------


def document(*pages: tuple[int, str]) -> SimpleNamespace:
    listed = [{"page": p, "status": s, "method": "ocr", "notes": []} for p, s in pages]
    return SimpleNamespace(title="Rules", extraction={"pages": listed})


def test_pages_that_could_not_be_read_are_named():
    d = document((3, "unreadable"), (4, "ocr_required"), (9, "warnings"))
    assert "pages 3 and 4 of Rules" in unread_note([d])
    assert "page 9 of Rules may have reading mistakes" in doubtful_note([(d, 9), (d, 2)])
    assert doubtful_note([(d, 2)]) == unread_note([document()]) == ""
    old = SimpleNamespace(title="Old", extraction=None)  # read before pages had a status
    assert unread_note([old]) == doubtful_note([(old, 1)]) == ""


def test_many_pages_are_counted():
    assert pages_text([5]) == "page 5"
    assert pages_text(range(1, 21)).endswith("12 and 8 more")
    assert missed_note("fee", []) == ""


@pytest.mark.parametrize(
    ("question", "word"),
    [
        ("Find every mention of UGAPEC in the rulebook", "UGAPEC"),
        ("list all references to 'medical certificate'.", "medical certificate"),
        ("When is the last day of teaching?", ""),
    ],
)
def test_the_word_whose_mentions_are_asked_for(question, word):
    assert word_to_find(question) == word
    assert asks_for_every(question) == bool(word)


def test_pages_that_the_answer_does_not_cite_are_named():
    """Also a page that the AI had read and left out."""
    piece = SimpleNamespace(chunk=SimpleNamespace(document_id="d"))
    found = SimpleNamespace(reading=SimpleNamespace(pieces=[piece], word_on=[3, 16, 20]))
    cited = [SimpleNamespace(document_id="d", page=3), SimpleNamespace(document_id="x", page=16)]
    assert not_covered(found, cited) == [16, 20]


async def test_every_piece_with_the_word_is_read_first(db_session, ws):  # noqa: F811
    texts = [text(n) + (" The Zeta Board decides." if n in (2, 15, 19) else "") for n in range(20)]
    _, hits = await make_doc(db_session, ws, "Rules", texts)
    question = "Find every mention of the Zeta Board"
    got = await read(db_session, ws, question, hits[:1], budget=900)
    assert {3, 16, 20} <= {s.page for s in got.context.sources}
    assert got.word_on == [3, 16, 20] and not got.whole
    assert any("every passage" in n for n in got.notes)
    small = await read(db_session, ws, question, hits[:1], budget=150)
    assert small.word_on == [3, 16, 20] and not any("every passage" in n for n in small.notes)


# --- reading a document again -----------------------------------------------------------------


async def test_vectors_of_another_model_are_not_kept():
    prepared = SimpleNamespace(embed_texts=["one text"])
    (vector,) = await FakeEmbedder().embed(["one text"])
    assert await _same_model(FakeEmbedder(), prepared, {0: (uuid.uuid4(), vector)})
    other = [-x for x in vector]
    assert not await _same_model(FakeEmbedder(), prepared, {0: (uuid.uuid4(), other)})
