"""9C2 DO1-DO3, DO7: dates and amounts must survive parsing (headings, OCR noise filters,
the letterhead filter) and a scan with a tiny text layer is still OCR'd."""

from app.core.config import Settings
from app.services.rag.extraction.ocr import make_ocr
from app.services.rag.extraction.parsing import parse_pdf
from tests.fixture_builder import Para, build_pdf, build_scanned_pdf


def ocr():
    base = {"DATABASE_URL": "postgresql+asyncpg://u:p@db/x", "REDIS_URL": "redis://r/0"}
    return make_ocr(Settings(_env_file=None, JWT_SECRET="s" * 40, **base))  # type: ignore[arg-type]


def text_of(parsed) -> str:
    return "\n".join(b.text for b in parsed.blocks)


def test_a_bold_line_with_a_date_is_content_not_a_heading():
    # DO1: "Last date for fee payment: 20 March 2026" in bold became a section heading and
    # vanished from the text the AI sees.
    pdf = build_pdf(
        [
            [
                Para("Fee payment", bold=True),
                Para("Last date for fee payment: 20 March 2026", bold=True),
                Para("Late fee Rs. 500 per day", bold=True),
                Para("Pay at the accounts office between 10 a.m. and 4 p.m. on working days."),
            ]
        ]
    )
    parsed = parse_pdf(pdf)
    assert "20 March 2026" in text_of(parsed)
    assert "Rs. 500" in text_of(parsed)
    assert {b.section for b in parsed.blocks} == {"Fee payment"}


def test_an_ocr_line_that_is_only_a_date_is_kept():
    # DO2: lone numeric lines are dropped as clause numbers, but "12.03.2026" is a date
    pdf = build_scanned_pdf(
        [["NOTICE", "The library will remain closed on", "12.03.2026", "for stock taking."]]
    )
    assert "12.03.2026" in text_of(parse_pdf(pdf, ocr=ocr()))


def test_the_letterhead_filter_keeps_different_dates_on_3_page_scans():
    # DO3: "Date: 12.03.2026" and "Date: 18.04.2026" have the same letters, so on 3+ pages
    # they were taken for a letterhead and deleted.
    pages = [
        ["SUNRISE INSTITUTE OF TECHNOLOGY", f"Date: {d}", f"Circular {n} about the exam hall."]
        for n, d in ((1, "12.03.2026"), (2, "18.04.2026"), (3, "20.05.2026"))
    ]
    text = text_of(parse_pdf(build_scanned_pdf(pages), ocr=ocr()))
    for day in ("12.03.2026", "18.04.2026", "20.05.2026"):
        assert day in text
    assert "SUNRISE INSTITUTE" not in text  # the real letterhead still goes


def test_a_scan_with_a_tiny_text_layer_is_ocrd():
    # DO7: "Scanned with CamScanner" (or a page number) made the page count as text
    pdf = build_pdf([[Para("Scanned with CamScanner")]])
    calls = []

    def fake_ocr(page):
        calls.append(page.page_number)
        return "The institute will remain closed on 03.11.2026 due to the cyclone."

    parsed = parse_pdf(pdf, ocr=fake_ocr)
    assert calls == [1]
    assert "03.11.2026" in text_of(parsed)


def test_a_normal_text_page_is_not_ocrd():
    pdf = build_pdf([[Para("The institute will remain closed on 3 November due to the cyclone.")]])
    calls = []
    parse_pdf(pdf, ocr=lambda page: calls.append(page) or "x")
    assert calls == []
