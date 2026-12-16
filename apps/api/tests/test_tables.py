"""Table parsing (SPEC C6): each table row becomes one searchable "Header: value" line."""

from app.ingest.chunking import chunk_blocks
from app.ingest.parsing import parse_document, parse_pdf, table_rows_to_text
from app.services.files import PDF_MIME
from tests.fixture_builder import Grid, Para, build_docx, build_pdf, fixtures_dir


def test_rows_become_header_value_lines():
    rows = [["Date", "Day", "Event"], ["15 Aug", "Friday", "Independence Day"]]
    assert table_rows_to_text(rows) == ["Date: 15 Aug, Day: Friday, Event: Independence Day"]


def test_empty_cells_are_left_out_and_cells_are_cleaned():
    rows = [["Date", "Event", "Note"], ["2 Oct", " Gandhi\nJayanti ", ""], ["", "", None]]
    assert table_rows_to_text(rows) == ["Date: 2 Oct, Event: Gandhi Jayanti"]


def test_merged_first_column_keeps_its_value_on_every_row():
    # pdfplumber gives None for a cell covered by a merged cell above it.
    rows = [
        ["Month", "Date", "Event"],
        ["August", "15", "Independence Day"],
        [None, "27", "Ganesh Chaturthi"],
        ["October", "2", "Gandhi Jayanti"],
    ]
    assert table_rows_to_text(rows) == [
        "Month: August, Date: 15, Event: Independence Day",
        "Month: August, Date: 27, Event: Ganesh Chaturthi",
        "Month: October, Date: 2, Event: Gandhi Jayanti",
    ]


def test_title_row_above_the_header_stays_plain_text():
    rows = [
        ["Odd Semester 2025", "Odd Semester 2025", "Odd Semester 2025"],  # merged title (DOCX)
        ["Date", "Day", "Event"],
        ["14 Jul", "Monday", "Classes begin"],
    ]
    assert table_rows_to_text(rows) == [
        "Odd Semester 2025",
        "Date: 14 Jul, Day: Monday, Event: Classes begin",
    ]


def test_repeated_header_rows_are_skipped():
    rows = [["Date", "Event"], ["1 Jan", "New Year"], ["Date", "Event"], ["26 Jan", "Republic Day"]]
    assert table_rows_to_text(rows) == [
        "Date: 1 Jan, Event: New Year",
        "Date: 26 Jan, Event: Republic Day",
    ]


def test_one_column_tables_and_header_only_tables():
    assert table_rows_to_text([["Rules"], ["Bring your ID"]]) == ["Rules", "Bring your ID"]
    assert table_rows_to_text([["Date", "Event"]]) == ["Date, Event"]
    assert table_rows_to_text([[None, ""], []]) == []


def test_pdf_table_rows_are_blocks_in_reading_order_without_duplicates():
    parsed = parse_document((fixtures_dir() / "academic_calendar_table.pdf").read_bytes(), PDF_MIME)
    texts = [b.text for b in parsed.blocks]
    assert texts == [
        "Odd semester dates for all B.Tech programmes.",
        "Date: 14 Jul 2025, Day: Monday, Event: Classes begin",
        "Date: 15 Aug 2025, Day: Friday, Event: Independence Day holiday",
        "Date: 22 Sep 2025, Day: Monday, Event: Mid-semester exams begin",
        "Date: 17 Nov 2025, Day: Monday, Event: End-semester exams begin",
        "Dates may change. Check the notice board for updates.",
    ]
    assert {b.section for b in parsed.blocks} == {
        "Sunrise Institute of Technology: Academic Calendar 2025-26"
    }


def test_a_box_around_one_paragraph_is_not_a_table():
    pdf = build_pdf([[Para("Intro text."), Grid([["Note: bring your hall ticket."]])]])
    texts = [b.text for b in parse_pdf(pdf).blocks]
    assert "Note: bring your hall ticket." in "\n".join(texts)


def test_table_rows_are_never_split_across_chunks():
    rows = [["Date", "Event"]] + [
        [f"{d} Jan", f"Event number {d} of the month"] for d in range(1, 26)
    ]
    pdf = build_pdf([[Grid(rows, row_height=18, size=8)]])
    chunks = chunk_blocks(parse_pdf(pdf).blocks, max_tokens=60, overlap_tokens=10)
    assert len(chunks) > 1
    for chunk in chunks:
        for line in chunk.content.split("\n"):
            assert line.startswith("Date: ") and ", Event: Event number" in line


def test_docx_tables_use_the_same_format():
    data = build_docx([("table", [["Member", "Books", "Days"], ["Faculty", "10", "90"]])])
    blocks = parse_document(
        data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ).blocks
    assert [b.text for b in blocks] == ["Member: Faculty, Books: 10, Days: 90"]
