"""D81: reading order, columns and tables without lines (services/rag/extraction/layout.py)."""

from app.services.rag.extraction.layout import FoundTable, Line, is_number, page_items


def words(text: str, x: float, y: float, *, size=10.0, bold=False) -> list[dict]:
    """The words of one piece of text at (x, y), 5 points a letter."""
    out = []
    for w in text.split():
        out.append(
            {
                "text": w,
                "x0": x,
                "x1": x + 5 * len(w),
                "top": y,
                "bottom": y + size,
                "size": size,
                "fontname": "Arial-Bold" if bold else "Arial",
            }
        )
        x += 5 * len(w) + 3
    return out


def lines(items) -> list[str]:
    return [i.text for i in items if isinstance(i, Line)]


def test_two_columns_are_read_one_after_the_other():
    page = words("A Title Across The Whole Page Of This Paper", 40, 20, size=16)
    for i in range(8):
        page += words(f"left column line number {i} has words", 40, 60 + 14 * i)
        page += words(f"right column line number {i} has words", 310, 60 + 14 * i)
    got = lines(page_items(page))
    assert got[0].startswith("A Title")
    assert [t.split()[0] for t in got[1:]] == ["left"] * 8 + ["right"] * 8


def test_a_table_without_lines_keeps_its_column_names():
    page = words("Results of the year", 40, 20, bold=True, size=13)
    rows = [("Particulars", "2023-24", "2022-23"), ("Revenue", "5,894.90", "18,552.38")]
    rows += [("Other income", "2,991.88", "41,759.59"), ("Finance costs", "(1,392.54)", "9,870.90")]
    for n, row in enumerate(rows):
        for x, cell in zip((40, 300, 420), row, strict=True):
            page += words(cell, x, 60 + 20 * n, bold=n == 0)
    (table,) = [i for i in page_items(page) if isinstance(i, FoundTable)]
    assert table.rows[0] == ["Particulars", "2023-24", "2022-23"]
    assert table.rows[3] == ["Finance costs", "(1,392.54)", "9,870.90"]


def test_an_address_above_a_table_is_not_its_header():
    page = []
    for n, (a, b) in enumerate([("Bill to", "Bank"), ("Meera Rao", "First Harbour Bank")]):
        page += words(a, 40, 20 + 15 * n, bold=n == 0) + words(b, 310, 20 + 15 * n, bold=n == 0)
    rows = [("Item", "Qty", "Amount"), ("Chair", "4", "28,692.00"), ("Desk", "2", "9,100.00")]
    for n, row in enumerate(rows):
        for x, cell in zip((40, 250, 500), row, strict=True):
            page += words(cell, x, 65 + 20 * n, bold=n == 0)
    items = page_items(page)
    (table,) = [i for i in items if isinstance(i, FoundTable)]
    assert table.rows[0] == ["Item", "Qty", "Amount"]
    assert "Meera Rao | First Harbour Bank" in lines(items)


def test_side_by_side_boxes_with_headings_are_read_apart():
    page = words("Skills", 40, 20, bold=True) + words("Experience", 200, 20, bold=True)
    left = ["Rust", "Go"]
    right = ["Lumora Labs engineer since 2021", "Built a payment service for many people"]
    for n, (a, b) in enumerate(zip(left, right, strict=True)):
        page += words(a, 40, 40 + 20 * n) + words(b, 200, 40 + 20 * n)
    page += words("Languages", 40, 90, bold=True) + words("Education", 200, 90, bold=True)
    page += words("English", 40, 110) + words("Computer science degree in 2018", 200, 110)
    got = lines(page_items(page))
    assert got == ["Skills", *left, "Languages", "English", "Experience", *right, "Education",
                   "Computer science degree in 2018"]  # fmt: skip


def test_plain_text_and_loose_pairs_stay_lines():
    page = words("The weight and the supply of the unit are listed here.", 40, 20)
    page += words("Weight", 40, 40) + words("9.1 kg", 200, 40)
    page += words("1.", 40, 60) + words("Unplug the unit", 60, 60)
    assert lines(page_items(page)) == [
        "The weight and the supply of the unit are listed here.",
        "Weight | 9.1 kg",
        "1. Unplug the unit",
    ]


def test_a_year_is_a_column_name_and_an_amount_is_not():
    assert [is_number(t) for t in ("2023-24", "2024", "FY 2024-25", "Note")] == [False] * 4
    assert all(is_number(t) for t in ("5,894.90", "(752.60)", "18%", "-", "Rs. 500"))


def test_a_raised_th_stays_in_its_date():
    page = words("Closed on 27", 40, 40, size=12)
    end = page[-1]["x1"]
    page += [
        {"text": "th", "x0": end, "x1": end + 6, "top": 39, "bottom": 46, "size": 7.0,
         "fontname": "Arial"},
        *words("and 28 October", end + 10, 40, size=12),
    ]  # fmt: skip
    assert lines(page_items(page)) == ["Closed on 27th and 28 October"]
