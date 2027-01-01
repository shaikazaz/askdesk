"""D108: a new question gets its own evidence, every part of a question is searched, an exception
stays with its rule, and a table is a table. All texts are made up."""

import uuid
from types import SimpleNamespace

import pytest

from app.models import Chunk
from app.services.rag.context.reading import Piece, is_contents, pieces_of
from app.services.rag.context.row_filter import Record, choose_rows
from app.services.rag.grounding.grounding import (
    NOT_CONFIRMED,
    ground_answer,
    left_out_conditions,
    with_left_out_conditions,
)
from app.services.rag.query.focus import question_parts
from app.services.rag.query.rewrite import stands_alone
from app.services.rag.retrieval.search import ROW_MARKER
from tests.test_grounding import check, src


def record(*cells: str, columns=("Stage", "Start"), table="Projects") -> Record:
    return Record(uuid.uuid4(), 1, table, tuple(columns), cells)


# --- a row of another topic is not added ------------------------------------------------------

STAGES = [record("Stage I", "January"), record("(Final) Stage II", "June")]


def test_a_joined_word_names_no_label_of_a_table():
    question = "List the credit limits and explain the exception for final-semester students."
    chosen = choose_rows(question, STAGES)
    assert not chosen.is_list and not chosen.fits and not chosen.wanted


def test_one_row_with_a_label_is_read_but_is_no_list():
    chosen = choose_rows("List the limits for all final year students", STAGES)
    assert chosen.wanted == {STAGES[1].id}
    assert not chosen.is_list and not chosen.left_out


def test_several_rows_with_the_label_are_still_a_complete_list():
    rows = [record(f"Meeting {n} (Tentative)", "May") for n in range(3)] + STAGES
    chosen = choose_rows("List every tentative meeting", rows)
    assert chosen.is_list and len(chosen.fits) == 3


# --- a new question and a follow-up -----------------------------------------------------------


def test_a_complete_question_never_sees_the_chat_and_a_follow_up_does():
    assert stands_alone("List the maximum semester credits for every category of students")
    assert stands_alone("A student misses the final exam without a grade. Explain the re-exam")
    assert not stands_alone("And what is their limit?")
    assert not stands_alone("Explain it in a table")


# --- every part is searched -------------------------------------------------------------------


def test_also_explain_asks_and_also_include_does_not():
    question = (
        "A student misses the exam. Explain the first grade given, the chance of a second exam, "
        "and the effect of medical documents. Also explain the limit and top grade of a repeat "
        "exam. Also include page numbers."
    )
    parts = question_parts(question)
    assert any("top grade of a repeat exam" in p for p in parts)
    assert not any("page numbers" in p for p in parts)


# --- the table of contents --------------------------------------------------------------------


def rows_piece(columns: list[str], rows: list[list[str]]) -> Piece:
    lines = [", ".join(f"{c}: {v}" for c, v in zip(columns, r, strict=True)) for r in rows]
    embed = f"T\n{ROW_MARKER} {', '.join(columns)}\n"
    whole = Chunk(id=uuid.uuid4(), content="\n".join(lines), embed_text="", chunk_index=0)
    single = [
        Chunk(id=uuid.uuid4(), content=x, embed_text=embed + x, chunk_index=i + 1)
        for i, x in enumerate(lines)
    ]
    return pieces_of([whole, *single])[0]


def test_a_table_of_contents_is_told_from_a_table_with_facts():
    index = [["4.1", "Registration", "15"], ["4.2", "Projects", "17"], ["5", "Grades", "28"]]
    assert is_contents(rows_piece(["Section", "Title", "Page"], index))
    assert not is_contents(rows_piece(["Section", "Title", "Credits"], index))
    dotted = "\n".join(f"Chapter {n} ........ {n * 4}" for n in range(1, 7))
    assert is_contents(Piece(SimpleNamespace(content=dotted)))
    assert not is_contents(Piece(SimpleNamespace(content="Rule one.\nRule two.\nSee page 4")))


# --- tables in an answer ----------------------------------------------------------------------

SOURCE = "Stage I starts in January and ends in October. Stage II starts in June and ends in July."
TABLE = (
    "| Stage | Start | End |\n|---|---|---|\n"
    "| Stage I | January | October [S1] |\n| Stage II | June | July [S1] |"
)


def test_a_requested_table_stays_a_table():
    out = check(
        f"The stages:\n\n{TABLE}\n\nBoth are needed [S1].", SOURCE, question="Show it in a table"
    )
    assert (
        "| Stage | Start | End |\n|---|---|---|\n"
        "| Stage I | January | October [S1] |\n| Stage II | June | July [S1] |\n\n"
    ) in out.text
    assert check(TABLE, SOURCE, question="When do the stages start?").text.startswith("- Stage I")


def test_a_wrong_cell_is_marked_and_the_rest_of_the_row_stays():
    wrong = TABLE.replace("| June |", "| 14 June |")
    out = check(wrong, SOURCE, question="Present both stages in a table")
    assert f"| Stage II | {NOT_CONFIRMED} | July [S1] |" in out.text
    assert out.dropped_ungrounded == 1


@pytest.mark.parametrize(
    "question", ["What does the table on page 4 say?", "Which row of the table of fees applies?"]
)
def test_a_question_about_a_table_asks_for_no_table(question):
    assert check(TABLE, SOURCE, question=question).text.startswith("- Stage I")


def test_a_line_that_only_names_sources_is_left_out():
    text = "Stage I starts in January [S1].\n\n*Source: page 17 of the guidelines.* [S2]"
    assert check(text, SOURCE, "Index: stages 17").text == "Stage I starts in January [S1]."


# --- the right source, and the words of the document ------------------------------------------

RULES = (
    "Every student must register for a minimum of 18 credits each semester. In case a student has "
    "completed most of the requirements, he may register for the remaining courses."
)
FINAL = (
    "Students in the 8th semester may register for 54 credits on recommendation of the Faculty "
    "Adviser and the PIC office."
)


def test_a_misspelled_office_does_not_hide_the_rule():
    said = (
        "Students in the 8th semester may register for 54 credits on recommendation of the "
        "Faculty Adviser and the PQ office [S1]."
    )
    sources = {1: src(1, FINAL)}
    assert ground_answer(said, sources).kept == 0
    out = ground_answer(said, sources, quote=True)
    assert out.text == f'The document says: "{FINAL}" [S1]'
    assert out.dropped_ungrounded == 1


def test_a_sentence_about_something_else_is_not_replaced():
    said = "Students in the 8th semester pay 900 rupees for the hostel and the mess together [S1]."
    assert ground_answer(said, {1: src(1, FINAL)}, quote=True).text == ""


def test_the_citation_moves_to_the_closest_source():
    other = " Other rules of the college stand here and say nothing about it." * 5
    grades = (
        f"Grade FF: second exam. {other} Only one result is given. {other} The best grade is DD."
    )
    rule = "A student with grade FF gets only one second exam, and the best result there is DD."
    said = "With grade FF only one second exam is given and the best result is DD [S1]."
    assert check(said, "Nothing here.", grades, rule).text.endswith("[S3].")


def test_a_source_that_only_adds_a_number_does_not_replace_the_rule():
    rule = "The credit limits are waived for students who completed the regular programme duration."
    years = "The regular programme duration for students is 4 years. Limits and credits differ."
    said = (
        "The credit limits are waived for students who completed the regular programme duration "
        "of 4 years [S1]."
    )
    assert check(said, rule, years).text.endswith("[S1][S2].")


def test_a_rule_keeps_its_in_case_and_its_other_cases():
    said = "Every student must register for at least 18 credits each semester [S1]."
    (left_out,) = left_out_conditions(said, {1: src(1, RULES)})
    assert '"In case a student has completed most' in left_out
    grades = (
        "The board examines such requests and converts the II grade into a DR status. In all "
        "other cases the II grade will be converted to FR grade."
    )
    said = "The board examines the request and converts the II grade into a DR status [S1]."
    (left_out,) = left_out_conditions(said, {1: src(1, grades)})
    assert "In all other cases" in left_out


def test_a_left_out_condition_stands_beside_its_rule():
    said = "- Every student must register for at least 18 credits each semester [S1].\n- More [S1]."
    first, second = with_left_out_conditions(said, {1: src(1, RULES)}).splitlines()
    assert first.startswith("- Every student") and "In case a student" in first
    assert second == "- More [S1]."
