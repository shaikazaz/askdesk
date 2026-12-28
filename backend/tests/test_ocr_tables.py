"""D97: a scanned table is read cell by cell. The pages are drawn here (invented text)."""

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.services.rag.extraction.grid import TALL, find_rows, read_by_cells
from app.services.rag.extraction.ocr import TesseractOcr, make_ocr, sure_text
from app.services.rag.extraction.parsing import _clean_ocr_line, _is_ocr_heading, parse_pdf
from tests.test_ocr import settings

DPI = 150
P = DPI / 72  # pixels in a point
LEFT = """LEVEL - 3: Rough Play and
Consequences
1. Throwing a kite at any person,
or at a parked balloon of the
club.
2. Singing after ten in the evening
in the reading tent."""
RIGHT = """For Point 1
Imposing a Fine of INR
15,000/-
For Point 2
Imposing a Fine of INR
700/-"""


def page() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("L", (round(595 * P), round(842 * P)), 255)
    return image, ImageDraw.Draw(image)


def grid(draw, xs, ys, lean=0.0) -> None:
    for x in xs:
        draw.line([(x * P, ys[0] * P), ((x + lean) * P, ys[-1] * P)], fill=60, width=2)
    for y in ys:
        draw.line([(xs[0] * P, y * P), (xs[-1] * P, y * P)], fill=60, width=2)


def text(draw, x, y, words, size=11) -> None:
    font = ImageFont.load_default(size * P)
    for i, line in enumerate(words.split("\n")):
        draw.text((x * P, (y + i * size * 1.5) * P), line, fill=0, font=font)


def as_pdf(image: Image.Image, tmp_path) -> bytes:
    path = tmp_path / "scan.pdf"
    image.save(path, "PDF", resolution=DPI)
    return path.read_bytes()


@pytest.mark.parametrize("lean", [0.0, 2.5])
def test_the_rows_and_columns_of_a_drawn_table(lean):
    image, draw = page()
    grid(draw, (70, 330, 520), (100, 130, 420), lean)
    text(draw, 76, 140, LEFT)
    text(draw, 336, 140, RIGHT)
    rows = find_rows(image, DPI)
    assert [(round(r.top, -1), round(r.bottom, -1), len(r.edges)) for r in rows] == [
        (100, 130, 3),
        (130, 420, 3),
    ]


def test_text_a_stamp_and_a_single_box_are_no_table():
    image, draw = page()
    text(draw, 70, 80, "\n".join(["Members of the club bring their own string and tape."] * 20))
    draw.ellipse([350 * P, 700 * P, 412 * P, 762 * P], outline=0, width=3)
    for x in (365, 380, 395):
        draw.line([(x * P, 710 * P), (x * P, 750 * P)], fill=0, width=3)
    assert find_rows(image, DPI) == []
    grid(draw, (60, 540), (70, 500))  # a frame around a paragraph
    assert find_rows(image, DPI) == []


def test_a_table_with_one_line_in_each_row_is_read_as_before():
    image, draw = page()
    grid(draw, (70, 120, 330, 520), [100 + 15 * i for i in range(8)])
    assert len(find_rows(image, DPI)) == 7
    assert read_by_cells(image, DPI, lambda part, mode: "never asked") is None


def test_low_rows_stand_on_one_line_and_tall_cells_are_texts():
    image, draw = page()
    grid(draw, (70, 330, 520), (100, 140, 140 + TALL + 20))
    asked = []

    def read(part, mode):
        asked.append(mode)
        return f"cell {asked.count('6')}\nmore" if mode == "6" else ""

    out = read_by_cells(image, DPI, read)
    assert out == "cell 1 more | cell 2 more\n\ncell 3\nmore\n\ncell 4\nmore"


def test_the_amount_of_a_narrow_column_is_read_and_keeps_its_level(tmp_path):
    ocr = make_ocr(settings())
    if ocr is None:
        pytest.skip("Tesseract is not installed here")
    image, draw = page()
    grid(draw, (70, 330, 520), (100, 420))
    text(draw, 76, 110, LEFT)
    text(draw, 336, 110, RIGHT)
    blocks = parse_pdf(as_pdf(image, tmp_path), ocr=ocr).blocks
    said = "\n".join(b.text for b in blocks)
    assert "15,000/" in said and "700/" in said
    fine = next(b for b in blocks if "15,000/" in b.text)
    assert "Throwing a kite" not in fine.text  # the other column
    assert (fine.section or "").startswith("LEVEL - 3")


@pytest.mark.parametrize(
    ("line", "kept"),
    [("10,000/-", True), ("INR 750", True), ("750/-", True), ("13.21", False), ("17", False)],
)
def test_an_amount_alone_on_a_line_is_no_clause_number(line, kept):
    assert bool(_clean_ocr_line(line)) is kept


@pytest.mark.parametrize(
    ("line", "heading"),
    [
        ("LEVEL - 3: Rough Play and", True),
        ("Level 2", True),
        ("Part B - Membership", True),
        ("Annexure II", True),
        ("Category B: Groups: Maximum INR 50,000/", False),
        ("Level 1 Misconduct, Based on", False),
        ("Levels 5 and 6 shall apply to kites", False),
        ("Part of the money is paid back", False),
    ],
)
def test_a_named_part_is_a_heading(line, heading):
    assert _is_ocr_heading(line) is heading


def test_the_first_line_of_a_list_item_is_no_heading():
    class Reader:
        def __call__(self, page):
            return (
                "3. Kite Rules\n\n1. Throwing a kite at a\nPerson of the club.\n\n"
                "2. Leaving the tent without\n\nasking the keeper.\n\n4. Meals (Tent/Hall/\nBoat)"
            )

    image, _ = page()
    import io

    data = io.BytesIO()
    image.save(data, "PDF", resolution=DPI)
    blocks = parse_pdf(data.getvalue(), ocr=Reader()).blocks
    assert {b.section for b in blocks} == {"3. Kite Rules"}
    assert "1. Throwing a kite at a" in blocks[0].text


def row(level, block, line, word, sure):
    return f"5\t1\t{block}\t1\t{line}\t{level}\t0\t0\t9\t9\t{sure}\t{word}"


def test_lines_tesseract_is_not_sure_of_are_left_out():
    tsv = "\n".join(
        [
            "header",
            row(1, 1, 1, "Fine", 96),
            row(2, 1, 1, "of", 95),
            row(1, 1, 2, "INR", 91),
            row(1, 2, 1, "JPPN", 20),
            row(2, 2, 1, "ERS", 31),
            row(1, 3, 1, "Next", 90),
        ]
    )
    assert sure_text(tsv) == "Fine of\nINR\n\nNext"
    assert sure_text("header") == ""


def test_a_page_without_a_table_gets_the_same_call_as_before(monkeypatch):
    calls = []
    words = "the text of a page"
    ocr = TesseractOcr(binary="x")
    monkeypatch.setattr(ocr, "image_text", lambda png, dpi, *extra: calls.append(extra) or words)
    monkeypatch.setattr(ocr, "_image", lambda p: (page()[0], DPI))
    assert ocr(None) == words and calls == [()]
