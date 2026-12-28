"""Chunker (SPEC C3) and embed_text header (SPEC C4)."""

import datetime as dt
import itertools

from app.services.rag.chunking.chunking import (
    build_embed_text,
    build_header,
    chunk_blocks,
    count_tokens,
    split_sentences,
)
from app.services.rag.extraction.parsing import Block


def numbered_sentences(n: int, words: int = 12) -> list[str]:
    filler = " ".join(["word"] * (words - 2))
    return [f"Sentence {i} {filler}." for i in range(n)]


def test_split_sentences_basic():
    assert split_sentences("One is here. Two is here! Three? Yes.") == [
        "One is here.",
        "Two is here!",
        "Three?",
        "Yes.",
    ]


def test_abbreviations_decimals_and_lowercase_do_not_split():
    text = "Meet Dr. Rao at 10 a.m. in Room 5. Fees are Rs. 2.5 lakh, e.g. for B.Tech. students."
    assert split_sentences(text) == [
        "Meet Dr. Rao at 10 a.m. in Room 5.",
        "Fees are Rs. 2.5 lakh, e.g. for B.Tech. students.",
    ]


def test_list_items_and_blank_lines_are_boundaries():
    text = "Bring these:\n- hall ticket\n- ID card\n\nNew paragraph here"
    assert split_sentences(text) == [
        "Bring these:",
        "- hall ticket",
        "- ID card",
        "New paragraph here",
    ]


def test_chunks_respect_size_and_never_cut_sentences():
    sentences = numbered_sentences(100)
    chunks = chunk_blocks(
        [Block(" ".join(sentences), 1, "Rules")], max_tokens=400, overlap_tokens=60
    )
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.token_count <= 400
        assert chunk.token_count >= 300 or chunk is chunks[-1]  # chunks are filled up
        for part in split_sentences(chunk.content):
            assert part in sentences  # every piece is a whole sentence


def test_every_sentence_ends_up_in_a_chunk():
    sentences = numbered_sentences(80)
    chunks = chunk_blocks([Block(" ".join(sentences), 1, None)])
    text = " ".join(c.content for c in chunks)
    assert all(s in text for s in sentences)


def test_overlap_is_about_60_tokens_of_whole_sentences():
    sentences = numbered_sentences(100)  # each sentence is 15 tokens
    chunks = chunk_blocks([Block(" ".join(sentences), 1, None)], max_tokens=400, overlap_tokens=60)
    for first, second in itertools.pairwise(chunks):
        a, b = split_sentences(first.content), split_sentences(second.content)
        shared = [s for s in b if s in a]
        assert shared == a[-len(shared) :]  # the end of one chunk starts the next
        overlap = sum(count_tokens(s) for s in shared)
        assert 45 <= overlap <= 60


def test_page_and_section_changes_start_a_new_chunk():
    blocks = [
        Block("Page one, section A.", 1, "A"),
        Block("Page one, section B.", 1, "B"),
        Block("Page two, section B.", 2, "B"),
    ]
    chunks = chunk_blocks(blocks, min_words=0)  # boundaries only: no merging of short chunks
    assert [(c.page, c.section, c.content) for c in chunks] == [
        (1, "A", "Page one, section A."),
        (1, "B", "Page one, section B."),
        (2, "B", "Page two, section B."),
    ]


def test_blocks_in_one_section_join_with_line_breaks():
    blocks = [Block("Member | Books", None, "Limits"), Block("Student | 4", None, "Limits")]
    assert chunk_blocks(blocks)[0].content == "Member | Books\nStudent | 4"


def test_a_huge_table_without_full_stops_is_cut_at_rows():
    rows = [f"Monday {i:02d}:00 DBMS Room {i}" for i in range(200)]
    chunks = chunk_blocks([Block("\n".join(rows), 1, "Timetable")], max_tokens=100)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.token_count <= 100
        assert all(line in rows for line in chunk.content.split("\n"))  # whole rows only


def test_one_giant_line_is_cut_between_words_as_a_last_resort():
    chunks = chunk_blocks([Block("word " * 1000, 1, None)], max_tokens=400)
    assert all(c.token_count <= 400 for c in chunks)
    assert sum(c.content.count("word") for c in chunks) >= 1000


def test_no_blocks_no_chunks():
    assert chunk_blocks([]) == []


def test_header_format():
    date = dt.date(2025, 7, 1)
    assert (
        build_header("Exam Rules", date, "Hall tickets") == "Exam Rules · 2025-07-01 · Hall tickets"
    )
    assert build_header("Exam Rules", None, "Fees") == "Exam Rules · Fees"
    assert build_header("Exam Rules", date, None) == "Exam Rules · 2025-07-01"


def test_embed_text_is_header_then_content():
    text = build_embed_text("Exam Rules", dt.date(2025, 7, 1), "Fees", "The fee is Rs. 500.")
    assert text == "Exam Rules · 2025-07-01 · Fees\nThe fee is Rs. 500."


# --- no tiny chunks (human check: letterhead-only chunks in short scans) -------------------


def draft(content: str, page: int | None = 1, section: str | None = "S"):
    from app.services.rag.chunking.chunking import ChunkDraft

    return ChunkDraft(content, page, section, count_tokens(content))


LONG = "Students must collect their hall tickets from the department office before the exam."


def test_real_words_ignore_logo_junk_but_count_numbers():
    from app.services.rag.chunking.chunking import count_real_words

    assert count_real_words('a" COLLEGE DC Ww |') == 1
    assert count_real_words("Holiday on 19 Oct 2026.") == 4
    assert count_real_words(LONG) == 13


def test_small_chunk_joins_the_next_one_which_keeps_its_section():
    from app.services.rag.chunking.chunking import merge_small_chunks

    merged = merge_small_chunks(
        [draft("Demo Nagar", section="DEMO COLLEGE"), draft(LONG, section="CIRCULAR")]
    )
    assert [(c.content, c.section) for c in merged] == [
        (f"DEMO COLLEGE\nDemo Nagar\n{LONG}", "CIRCULAR")
    ]


def test_small_last_chunk_joins_the_previous_one():
    from app.services.rag.chunking.chunking import merge_small_chunks

    merged = merge_small_chunks(
        [draft(LONG, section="Rules"), draft("Registrar", section="Signed")]
    )
    assert [(c.content, c.section) for c in merged] == [(f"{LONG}\nSigned\nRegistrar", "Rules")]


def test_small_chunks_never_cross_pages():
    from app.services.rag.chunking.chunking import merge_small_chunks

    merged = merge_small_chunks([draft(LONG, page=1), draft("Demo Nagar " + LONG, page=2)])
    assert [c.page for c in merged] == [1, 2]


def test_a_page_with_too_few_real_words_is_skipped():
    from app.services.rag.chunking.chunking import merge_small_chunks

    merged = merge_small_chunks(
        [draft(LONG, page=1), draft("ASKDESK DEMO COLLEGE", page=2), draft("Ww", page=2)]
    )
    assert [c.page for c in merged] == [1]


def test_word_files_are_never_skipped():
    from app.services.rag.chunking.chunking import merge_small_chunks

    assert len(merge_small_chunks([draft("Short note.", page=None)])) == 1


def test_no_chunk_under_12_real_words_from_chunk_blocks():
    from app.services.rag.chunking.chunking import count_real_words

    blocks = [
        Block("Demo Nagar", 1, "DEMO COLLEGE"),
        Block(LONG + " " + LONG, 1, "CIRCULAR"),
        Block("Registrar", 1, "Signature"),
        Block("Only a logo", 2, None),
    ]
    chunks = chunk_blocks(blocks)
    assert len(chunks) == 1 and chunks[0].page == 1
    assert all(count_real_words(c.content) >= 12 for c in chunks)
