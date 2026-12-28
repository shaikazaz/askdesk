"""Table parsing (SPEC C6): each table row becomes one searchable "Header: value" line."""

from app.services.documents.files import PDF_MIME
from app.services.rag.chunking.chunking import chunk_blocks
from app.services.rag.extraction import parsing
from app.services.rag.extraction.parsing import parse_document, parse_pdf, table_rows_to_text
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


# --- D85: found while checking the reader against the original PDFs ---


def _lines(*items) -> list[str]:
    return "\n".join(b.text for b in parse_pdf(build_pdf([list(items)])).blocks).split("\n")


HEAD = ["No.", "Event", "Date"]


def test_a_row_without_a_line_above_or_below_it_stays_in_the_table():
    """A page break often cuts the line above the first row; that row was read as loose text."""
    rows = [HEAD, ["1.", "Seed Fair", "10.12.2026"], ["2.", "Kite Day", "14.12.2026"]]
    whole = _lines(Grid(rows))
    assert whole == [
        "No.: 1., Event: Seed Fair, Date: 10.12.2026",
        "No.: 2., Event: Kite Day, Date: 14.12.2026",
    ]
    assert _lines(Grid(rows, open_top=True)) == whole
    assert _lines(Grid(rows, open_bottom=True)) == whole
    assert _lines(Grid(rows, open_top=True, open_bottom=True)) == whole


def test_text_near_a_table_does_not_become_a_row():
    rows = [HEAD, ["1.", "Seed Fair", "10.12.2026"]]
    lines = _lines(Para("Events of the month:"), Grid(rows), Para("Dates may change."))
    assert lines == [
        "Events of the month:",
        "No.: 1., Event: Seed Fair, Date: 10.12.2026",
        "Dates may change.",
    ]


def test_the_second_line_of_a_long_name_joins_its_row():
    rows = [HEAD, ["7.", "Garden", "24.11.2026"], ["", "Festival", ""], ["8.", "Expo", "1.12.2026"]]
    assert table_rows_to_text(rows) == [
        "No.: 7., Event: Garden Festival, Date: 24.11.2026",
        "No.: 8., Event: Expo, Date: 1.12.2026",
    ]


def test_a_row_of_its_own_is_never_joined():
    # a total, a second date, a row with two cells, and a table without numbers
    total = [["No.", "Item", "Days"], ["1.", "Odd", "96"], ["", "Total days", ""]]
    assert table_rows_to_text(total)[-1] == "Item: Total days"
    date = [HEAD, ["1.", "Exams", "4.1.2027"], ["", "", "19.1.2027"]]
    assert table_rows_to_text(date)[-1] == "Date: 19.1.2027"
    two = [HEAD, ["1.", "Exams", "4.1.2027"], ["", "Results", "8.2.2027"]]
    assert table_rows_to_text(two)[-1] == "Event: Results, Date: 8.2.2027"
    plain = [["Office", "Work"], ["Library", "Books"], ["", "Reading room"]]
    assert table_rows_to_text(plain)[-1] == "Work: Reading room"


def test_a_column_name_with_letter_gaps_is_one_word():
    rows = [["S. No.", "D a te"], ["1.", "03.06.2026"]]
    assert table_rows_to_text(rows) == ["S. No.: 1., Date: 03.06.2026"]
    for name in ("From D to", "Name of it", "A B C", "I to V"):  # real words stay
        assert table_rows_to_text([["No.", name], ["1.", "x"]]) == [f"No.: 1., {name}: x"]


def test_the_middle_of_a_bold_sentence_is_not_a_heading():
    parsed = parse_pdf(
        build_pdf(
            [
                [
                    Para("Notice", size=18, bold=True),
                    Para("Classes stay closed on Friday because of heavy rain in the town."),
                    Para(
                        "Note: All service teams (Hostels, Kitchen, Garden,\n"
                        "Transport, etc.) will work in line with the\ncampus rules.",
                        bold=True,
                    ),
                    Para("Contact", bold=True),
                    Para("Ask at the front desk between nine and five on every working day."),
                ]
            ]
        )
    )
    assert {b.section for b in parsed.blocks} == {"Notice", "Contact"}
    text = "\n".join(b.text for b in parsed.blocks)
    assert "Transport, etc.) will work in line with the\ncampus rules." in text


def test_a_long_heading_over_two_lines_is_still_a_heading():
    parsed = parse_pdf(
        build_pdf(
            [
                [
                    Para(
                        "Rules for the use of the central library and\nthe reading rooms", bold=True
                    ),
                    Para("Books are lent for fourteen days to every member of the campus."),
                ]
            ]
        )
    )
    assert {b.section for b in parsed.blocks} == {
        "Rules for the use of the central library and the reading rooms"
    }


def test_a_small_section_keeps_its_heading_when_it_joins_the_next_one():
    page = [
        Para("Refund", size=14, bold=True),
        Para("Not possible."),
        Para("Fees", size=14, bold=True),
        Para("The fee for the short course is 500 rupees and is paid at the front desk office."),
    ]
    chunks = chunk_blocks(parse_pdf(build_pdf([page])).blocks, max_tokens=200, overlap_tokens=20)
    assert [c.section for c in chunks] == ["Fees"]
    assert chunks[0].content.startswith("Refund\nNot possible.\n")


def test_a_bold_note_at_the_end_of_a_page_is_not_under_the_next_heading():
    pages = [
        [
            Para("Odd semester", size=16, bold=True),
            Para("Classes are held on ninety working days between August and December."),
            Para("Note: Holidays can change", bold=True),
        ],
        [
            Para("Even semester", size=16, bold=True),
            Para("Classes are held on eighty working days between January and May."),
        ],
    ]
    chunks = chunk_blocks(parse_pdf(build_pdf(pages)).blocks, max_tokens=200, overlap_tokens=20)
    first = [c for c in chunks if c.page == 1]
    assert "Note: Holidays can change" in "\n".join(c.content for c in first)
    assert {c.section for c in first} == {"Odd semester"}
    assert "Even semester" not in "\n".join(c.content for c in first)


# --- D86: headers with two rows, tables side by side -----------------------------------------


def _merged(*cells: tuple[str, int]) -> list[str | None]:
    """A row with merged cells the way pdfplumber gives it: ("Month", 5) -> Month, None x 4."""
    return [x for text, wide in cells for x in (text, *[None] * (wide - 1))]


def test_every_number_keeps_its_month_under_a_header_with_two_rows():
    rows = [
        _merged(("Month", 5), ("Total\nWorking\ndays", 1)),
        [*_merged(("Day", 1), ("July-26", 2), ("August-26", 2)), None],
        ["Mon", "6", "13", "3", "H", "3"],
        [*_merged(("Total\nDays", 1), ("0", 2), ("19", 2)), "19"],
    ]
    assert table_rows_to_text(rows) == [
        "Day: Mon, July-26: 6, 13, August-26: 3, H, Total Working days: 3",
        "Day: Total Days, July-26: 0, August-26: 19, Total Working days: 19",
    ]


def test_a_group_name_over_its_columns_stays_in_their_names():
    rows = [
        ["Roll No.", *_merged(("Marks", 2)), "Grade"],
        [None, "Internal", "External", None],
        ["21", "18", "55", "A"],
        ["22", "12", "", "B"],
    ]
    assert table_rows_to_text(rows) == [
        "Roll No.: 21, Marks Internal: 18, Marks External: 55, Grade: A",
        "Roll No.: 22, Marks Internal: 12, Grade: B",
    ]


def test_the_first_row_of_data_is_not_a_second_header():
    rows = [
        ["Fee", *_merged(("Dates", 2))],
        ["Tuition", "01.07.2026", "10.07.2026"],
        ["Hostel", "02.07.2026", "12.07.2026"],
    ]
    assert table_rows_to_text(rows) == [
        "Fee: Tuition, Dates: 01.07.2026, 10.07.2026",
        "Fee: Hostel, Dates: 02.07.2026, 12.07.2026",
    ]
    plain = [["Name", "City"], ["Asha", "Pune"], ["Ravi", "Delhi"]]
    assert table_rows_to_text(plain) == ["Name: Asha, City: Pune", "Name: Ravi, City: Delhi"]


def test_two_tables_side_by_side_do_not_share_a_title():
    """The long table on the left has no title; the short one beside it has. The rows on the
    left were filed under the title of the right one ("Festivals on a weekend")."""
    left = Grid([["No.", "Festival", "Date"]] + [[f"{i}.", f"Fest {i}", f"0{i}.09.2026"]
        for i in range(1, 7)], col_width=70)  # fmt: skip
    right = Grid(
        [
            ("Festivals on a weekend 2026",),
            ["No.", "Festival", "Date"],
            ["1.", "Lamps", "08.11.2026"],
        ],
        col_width=70,
        x=320,
        beside=True,
    )
    blocks = parse_pdf(build_pdf([[left, right]])).blocks
    texts = [b.text for b in blocks]
    title = texts.index("Festivals on a weekend 2026")
    assert [t for t in texts if "Fest " in t] == texts[:6]
    assert title == 6 and "Lamps" in texts[7]
    assert {b.table_title for b in blocks[:6]} == {None}
    assert blocks[7].table_title == "Festivals on a weekend 2026"


# --- D105: coloured text boxes are not tables -------------------------------------------------

PARAGRAPH = "A student may take one more course with the approval of the adviser. " * 4


def test_a_paragraph_is_never_the_name_of_a_column():
    rows = [
        [PARAGRAPH, "See the notes below."],
        ["Course", "Credits"],
        ["Physics", "6"],
        ["Chemistry", "8"],
    ]
    lines = table_rows_to_text(rows)
    assert lines[1:] == ["Course: Physics, Credits: 6", "Course: Chemistry, Credits: 8"]
    assert lines[0].startswith("A student may take") and lines[0].endswith("notes below.")


def test_only_paragraphs_stay_plain_text_and_are_written_once():
    rows = [[PARAGRAPH, "One."], [PARAGRAPH + "Again.", "Two."]]
    lines = table_rows_to_text(rows)
    assert len(lines) == 2 and " ".join(lines).count("Again.") == 1


def test_a_long_real_column_name_is_kept():
    name = "Name of the event and of the department, school or directorate that organises it"
    assert table_rows_to_text([["No", name], ["1", "Expo"]]) == [f"No: 1, {name}: Expo"]


class _FakeTable:
    bbox = (0, 0, 100, 100)
    rows: tuple = ()

    def __init__(self, rows):
        self._rows = rows

    def extract(self):
        return self._rows


def test_a_frame_around_a_page_of_text_is_not_a_table(monkeypatch):
    frame = _FakeTable([["word " * 300, "a"], ["b", "c"]])
    real = _FakeTable([["Course", "Credits"], ["Physics", "6"]])
    monkeypatch.setattr(parsing, "_with_open_ends", lambda page, table: table)

    class Page:
        def filter(self, keep):
            return self

        def find_tables(self):
            return [frame, real]

    found = parsing._ruled_tables(Page())
    assert [t.rows for _, t in found] == [[["Course", "Credits"], ["Physics", "6"]]]
