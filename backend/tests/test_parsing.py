"""Parsing (SPEC C2): PDF page by page with sections, DOCX by section, clear errors."""

import pytest

from app.services.documents.files import DOCX_MIME, PDF_MIME
from app.services.rag.extraction.parsing import (
    NO_TEXT,
    ParseError,
    parse_document,
    parse_docx,
    parse_pdf,
)
from tests.fixture_builder import Para, build_docx, build_pdf, fixtures_dir


def test_pdf_blocks_keep_their_page_and_section():
    pdf = build_pdf(
        [
            [Para("Rules", size=18, bold=True), Para("Intro text on page one.")],
            [Para("Fees", size=14, bold=True), Para("The fee is Rs. 500.")],
            [Para("More about fees on page three.")],
        ]
    )
    parsed = parse_pdf(pdf)
    assert parsed.page_count == 3
    assert [(b.page, b.section, b.text) for b in parsed.blocks] == [
        (1, "Rules", "Intro text on page one."),
        (2, "Fees", "The fee is Rs. 500."),
        (3, "Fees", "More about fees on page three."),  # a section continues across pages
    ]


def test_short_bold_line_is_a_heading_but_a_bold_sentence_is_not():
    pdf = build_pdf(
        [
            [
                Para("Hostel timings", bold=True),
                Para("Gates close at 9 p.m. every day."),
                Para("Late entry needs the warden's written permission.", bold=True),
            ]
        ]
    )
    blocks = parse_pdf(pdf).blocks
    assert {b.section for b in blocks} == {"Hostel timings"}
    assert "warden's written permission." in blocks[0].text


def test_running_headers_and_page_numbers_are_dropped():
    pages = [
        [Para("Sunrise Institute"), Para(f"Body text of page {n}."), Para(f"Page {n} of 4")]
        for n in range(1, 5)
    ]
    text = " ".join(b.text for b in parse_pdf(build_pdf(pages)).blocks)
    assert "Sunrise Institute" not in text
    assert "Page 2 of 4" not in text
    assert "Body text of page 3." in text


def test_pages_without_text_are_counted():
    parsed = parse_pdf(build_pdf([[Para("Only page one has text.")], [], []]))
    assert (parsed.page_count, parsed.pages_without_text) == (3, 2)


def test_pdf_with_no_text_at_all_fails_with_a_clear_reason():
    with pytest.raises(ParseError, match="No selectable text"):
        parse_document(build_pdf([[], []]), PDF_MIME)
    assert "OCR" in NO_TEXT


def test_broken_files_raise_parse_error():
    with pytest.raises(ParseError, match="could not be read"):
        parse_document(b"%PDF-1.4 broken", PDF_MIME)
    with pytest.raises(ParseError, match="could not be read"):
        parse_document(b"PK\x03\x04 broken", DOCX_MIME)


def test_unknown_type_is_refused():
    with pytest.raises(ParseError):
        parse_document(b"hello", "text/plain")


def test_docx_sections_paragraphs_and_table_rows():
    data = build_docx(
        [
            ("title", "Library Handbook"),
            ("p", "Welcome."),
            ("h1", "Borrowing"),
            ("p", "Students may borrow 4 books."),
            ("table", [["Member", "Books"], ["Student", "4"]]),
            ("h2", "Fines"),
            ("p", "Rs. 2 per day."),
        ]
    )
    parsed = parse_docx(data)
    assert parsed.page_count is None
    assert [(b.page, b.section, b.text) for b in parsed.blocks] == [
        (None, "Library Handbook", "Welcome."),
        (None, "Borrowing", "Students may borrow 4 books."),
        (None, "Borrowing", "Member: Student, Books: 4"),  # table row with its headers
        (None, "Fines", "Rs. 2 per day."),
    ]


def test_docx_with_only_headings_has_no_text():
    with pytest.raises(ParseError, match="No selectable text"):
        parse_document(build_docx([("h1", "Empty")]), DOCX_MIME)


def test_committed_fixtures_parse():
    rules = parse_document((fixtures_dir() / "exam_rules_v1.pdf").read_bytes(), PDF_MIME)
    assert rules.page_count == 2
    assert {b.section for b in rules.blocks} >= {"1. Eligibility", "4. Results and revaluation"}
    assert any("75% attendance" in b.text for b in rules.blocks)
    handbook = parse_document((fixtures_dir() / "library_handbook.docx").read_bytes(), DOCX_MIME)
    assert any(b.text == "Member: Faculty, Books: 10, Days: 90" for b in handbook.blocks)


def test_a_docx_timeout_is_not_reported_as_a_damaged_file(monkeypatch):
    # 9C2 DO8: SoftTimeLimitExceeded was swallowed into "unreadable"
    import pytest
    from celery.exceptions import SoftTimeLimitExceeded

    from app.services.rag.extraction import parsing

    def slow(_data):
        raise SoftTimeLimitExceeded()

    monkeypatch.setattr(parsing.docx, "Document", slow)
    with pytest.raises(SoftTimeLimitExceeded):
        parsing.parse_docx(b"PK...")


# --- D81: headings that would vanish, unreadable fonts, pictures on text pages ----------------


def test_a_heading_with_nothing_under_it_is_kept_as_text():
    title = Para("Norvale Limited", size=20, bold=True)
    report = Para("Annual Report", size=15, bold=True)
    pdf = build_pdf([[title, report, Para("The board met four times in the year.")]])
    text = "\n".join(f"{b.section} {b.text}" for b in parse_pdf(pdf).blocks)
    assert "Norvale Limited" in text and "Annual Report" in text


def test_letters_without_a_character_map_count_as_unreadable():
    from app.services.rag.extraction.parsing import _unreadable_text

    assert _unreadable_text("(cid:12)(cid:7)(cid:3)" * 10)
    assert not _unreadable_text("A normal page with one odd sign (cid:12) in it.")
