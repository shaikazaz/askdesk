"""OCR for scanned pages (SPEC C6). Uses the real Tesseract program (installed in the Docker
image and in CI) on small generated scans, plus fakes for the error paths."""

import subprocess

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from pydantic import ValidationError

from app.core.config import Settings
from app.services.documents.files import PDF_MIME
from app.services.rag.extraction import ocr as ocr_module
from app.services.rag.extraction.ocr import OcrError, TesseractOcr, make_ocr
from app.services.rag.extraction.parsing import (
    NO_TEXT,
    NO_TEXT_AFTER_OCR,
    ParseError,
    _clean_ocr_line,
    fix_ocr_ordinal_dates,
    parse_document,
    parse_pdf,
)
from tests.fixture_builder import Para, build_pdf, build_scanned_pdf, fixtures_dir, merge_pdfs

TEXT_PAGE = build_pdf([[Para("Rules", size=16, bold=True), Para("This page has real text.")]])
SCAN_PAGE = build_scanned_pdf([["Hall tickets are issued 5 days before the exam."]])


class RecordingOcr:
    def __init__(self, text: str = "Text from OCR.", error: BaseException | None = None):
        self.text, self.error, self.pages = text, error, []

    def __call__(self, page) -> str:
        self.pages.append(page.page_number)
        if self.error is not None:
            raise self.error
        return self.text


def settings(**kw) -> Settings:
    base = {"DATABASE_URL": "postgresql+asyncpg://u:p@db/x", "REDIS_URL": "redis://r/0"}
    return Settings(_env_file=None, JWT_SECRET="s" * 40, **{**base, **kw})  # type: ignore[arg-type]


# --- real Tesseract ------------------------------------------------------------------------


def test_tesseract_is_installed():
    assert TesseractOcr().available, "install tesseract-ocr (Dockerfile and CI do)"


def test_scanned_fixture_is_read_by_ocr():
    data = (fixtures_dir() / "holiday_list_scan.pdf").read_bytes()
    parsed = parse_document(data, PDF_MIME, ocr=TesseractOcr())
    assert (parsed.pages_without_text, parsed.ocr_pages) == (1, 1)
    assert all(b.is_ocr and b.page == 1 for b in parsed.blocks)
    text = " ".join(b.text for b in parsed.blocks)
    for words in ("Republic Day", "26 January", "Independence Day", "Gandhi Jayanti"):
        assert words in text
    assert parsed.blocks[0].section == "HOLIDAY LIST 2025"  # ALL-CAPS line = heading


def test_only_pages_without_text_go_to_ocr():
    fake = RecordingOcr()
    parsed = parse_pdf(merge_pdfs(TEXT_PAGE, SCAN_PAGE, TEXT_PAGE), ocr=fake)
    assert fake.pages == [2]
    assert [(b.page, b.is_ocr) for b in parsed.blocks] == [(1, False), (2, True), (3, False)]


def test_mixed_pdf_with_real_ocr():
    parsed = parse_pdf(merge_pdfs(TEXT_PAGE, SCAN_PAGE), ocr=TesseractOcr())
    ocr_text = " ".join(b.text for b in parsed.blocks if b.is_ocr)
    assert "Hall tickets are issued 5 days before the exam." in ocr_text
    assert [b.text for b in parsed.blocks if not b.is_ocr] == ["This page has real text."]


def test_blank_scan_fails_with_the_after_ocr_reason():
    blank = build_scanned_pdf([[]])
    with pytest.raises(ParseError) as info:
        parse_document(blank, PDF_MIME, ocr=TesseractOcr())
    assert str(info.value) == NO_TEXT_AFTER_OCR


def test_without_ocr_a_scan_still_fails_clearly():
    with pytest.raises(ParseError) as info:
        parse_document(SCAN_PAGE, PDF_MIME, ocr=None)
    assert str(info.value) == NO_TEXT


# --- error paths ---------------------------------------------------------------------------


def test_a_failing_page_is_skipped_not_the_whole_document():
    fake = RecordingOcr(error=OcrError("tesseract crashed"))
    parsed = parse_pdf(merge_pdfs(TEXT_PAGE, SCAN_PAGE), ocr=fake)
    assert [b.text for b in parsed.blocks] == ["This page has real text."]
    assert parsed.ocr_pages == 0


def test_the_time_limit_is_not_swallowed_by_the_parser():
    fake = RecordingOcr(error=SoftTimeLimitExceeded())
    with pytest.raises(SoftTimeLimitExceeded):
        parse_pdf(SCAN_PAGE, ocr=fake)


def test_ocr_noise_lines_are_dropped():
    fake = RecordingOcr(text="| \n— ~\nReal line here.\n\nNEXT PART\nMore text.")
    parsed = parse_pdf(SCAN_PAGE, ocr=fake)
    assert [(b.section, b.text) for b in parsed.blocks] == [
        (None, "Real line here."),
        ("NEXT PART", "More text."),
    ]


def test_missing_binary_raises_ocr_error():
    not_found = TesseractOcr()
    not_found.binary = None
    with pytest.raises(OcrError, match="not installed"):
        not_found.image_text(b"x", 300)
    with pytest.raises(OcrError, match="could not start"):
        TesseractOcr(binary="/nonexistent/tesseract").image_text(b"x", 300)


def test_bad_exit_code_is_ocr_error():
    with pytest.raises(OcrError, match="exit"):
        TesseractOcr(binary="/bin/false").image_text(b"x", 300)


def test_timeout_is_ocr_error(monkeypatch):
    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="tesseract", timeout=60)

    monkeypatch.setattr(ocr_module.subprocess, "run", slow)
    with pytest.raises(OcrError, match="longer than 60"):
        TesseractOcr(binary="/usr/bin/tesseract").image_text(b"x", 300)


def test_tesseract_runs_with_one_thread(monkeypatch):
    seen = {}

    def record(args, **kwargs):
        seen.update(args=args, env=kwargs["env"])
        return subprocess.CompletedProcess(args, 0, stdout=b"ok", stderr=b"")

    monkeypatch.setattr(ocr_module.subprocess, "run", record)
    assert TesseractOcr(binary="/usr/bin/tesseract", dpi=250).image_text(b"x", 250) == "ok"
    assert seen["env"]["OMP_THREAD_LIMIT"] == "1"
    assert seen["args"][-4:] == ["-l", "eng", "--dpi", "250"]


# --- settings and memory limits ------------------------------------------------------------


def test_dpi_is_300_for_normal_pages_and_lower_for_huge_ones():
    ocr = TesseractOcr(dpi=300)
    assert ocr.dpi_for(595, 842) == 300  # A4
    huge = ocr.dpi_for(2384, 3370)  # A0 poster
    assert 72 <= huge < 300
    assert (2384 / 72 * huge) * (3370 / 72 * huge) <= ocr_module.MAX_PIXELS


@pytest.mark.parametrize("dpi", [301, 600, 50])
def test_ocr_dpi_setting_is_limited(dpi):
    with pytest.raises(ValidationError):
        settings(OCR_DPI=dpi)


def test_make_ocr_follows_settings(monkeypatch):
    assert make_ocr(settings(OCR_ENABLED=False)) is None
    built = make_ocr(settings(OCR_DPI=200))
    assert isinstance(built, TesseractOcr) and built.dpi == 200
    monkeypatch.setattr(ocr_module.shutil, "which", lambda name: None)
    assert make_ocr(settings()) is None  # not installed: OCR off, with a warning in the log


# --- letterhead, junk lines and OCR section names (human check, 2026-12-16) ----------------

# How Tesseract read a letterhead page (fictional names since 9G, same shape): the
# clause-number column first, then the letterhead (misread differently on each page), then the body.
LETTERHEAD_VARIANTS = [
    "—————Demm Nagnr",
    "——_——demo Nagar",
    "——————aDem Nagar",
    "-—Demm Nagar",
    "————_——-~Demo Nagar",
]


HEADINGS = [
    "Hostel Rules",
    "PENALTIES FOR BREACH",
    "Day Boarders",
    "RAGGING",
    "Library Conduct",
    "TRANSPORT",
    "Dress Code",
    "PROCESS OF DISCIPLINARY ACTION",
]


class PagedOcr:
    """Fake OCR that returns a different text for each page number."""

    def __init__(self, texts: dict[int, str]):
        self.texts = texts

    def __call__(self, page) -> str:
        return self.texts[page.page_number]


def code_of_conduct_page(n: int) -> str:
    body = (
        f"Students shall follow rule {n} of this code at all times on the campus and in\n"
        f"hostels, buses and University events, and report any breach to the warden {n}.\n"
    )
    heading = f"{n}. {HEADINGS[n - 1]}"
    return (
        f'a" DEMO COLLEGE\n{n}.1\n{n}.2\n{n}.3\nADC\n'
        f"{LETTERHEAD_VARIANTS[n % len(LETTERHEAD_VARIANTS)]}\n\n{heading}\n{body}"
    )


def parse_scanned(texts: dict[int, str]):
    return parse_pdf(build_pdf([[] for _ in texts]), ocr=PagedOcr(texts))


def test_letterhead_variants_and_clause_numbers_never_reach_the_text():
    parsed = parse_scanned({n: code_of_conduct_page(n) for n in range(1, 9)})
    text = "\n".join(b.text for b in parsed.blocks)
    for noise in ("Nagar", "Demm", "DEMO COLLEGE", "ADC", "—", "3.1"):
        assert noise not in text, noise
    assert text.count("Students shall follow rule") == 8  # the body is all there


def test_sections_come_from_body_headings_not_the_letterhead():
    parsed = parse_scanned({n: code_of_conduct_page(n) for n in range(1, 9)})
    sections = {b.section for b in parsed.blocks}
    assert "DEMO COLLEGE" not in sections and None not in sections
    assert {f"{n}. {h}" for n, h in enumerate(HEADINGS, start=1)} <= sections


def test_no_chunk_is_only_letterhead():
    from app.services.rag.chunking.chunking import chunk_blocks

    texts = {n: code_of_conduct_page(n) for n in range(1, 9)}
    texts[9] = "ADC\n———-——-——Demo Nagar\n"  # last page: only the letterhead
    chunks = chunk_blocks(parse_scanned(texts).blocks)
    assert chunks and all(len(c.content.split()) >= 20 for c in chunks)
    assert not any(c.page == 9 for c in chunks)


def test_a_body_line_on_a_few_pages_is_kept():
    texts = {n: f"Body of page {n} about fees and hostels.\n" for n in range(1, 11)}
    for n in (2, 5, 8):  # 3 of 10 pages: less than half, so not a letterhead
        texts[n] += "Contact the warden office.\n"
    text = "\n".join(b.text for b in parse_scanned(texts).blocks)
    assert text.count("Contact the warden office.") == 3


def test_long_lines_are_never_treated_as_letterhead():
    line = "All students must carry their identity cards inside the campus at all times."
    texts = {n: f"{line}\nPage body number {n} with more words here.\n" for n in range(1, 5)}
    text = "\n".join(b.text for b in parse_scanned(texts).blocks)
    assert text.count(line) == 4


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("——_——demo Nagar", "demo Nagar"),
        ("13.21", ""),  # lone clause number
        ("3.6", ""),
        ("#@a%&1$", ""),  # mostly symbols
        ("| — — |", ""),
        ("Fees: Rs. 500 per course.", "Fees: Rs. 500 per course."),
        ("Republic Day on 26 January", "Republic Day on 26 January"),
    ],
)
def test_ocr_line_cleaning(raw, clean):
    assert _clean_ocr_line(raw) == clean


@pytest.mark.parametrize(
    ("line", "is_heading"),
    [
        ("12. Ragging", True),
        ("8. Day Boarders", True),
        ("17. PENALTIES FOR RAGGING", True),
        ("PROCEDURE FOR HANDLING CASES", True),
        ("CIRCULAR", True),
        ("VV VV VV VV VV VV VV VV", False),
        ('a" DEMO COLLEGE', False),  # stray quote mark: not all caps
        ("12.1 The warden decides", False),  # sub-clause, not a heading
        ("1. Students must carry ID cards inside the campus always", False),  # too long
        ("The warden decides.", False),
    ],
)
def test_ocr_headings(line, is_heading):
    from app.services.rag.extraction.parsing import _is_ocr_heading

    assert _is_ocr_heading(line) is is_heading


def test_tiny_stamp_or_signature_blocks_are_dropped_but_short_facts_stay():
    texts = {1: "Republic Day on 26 January.\n\nCRN DARWN\nWw N\n"}
    texts[2] = "Holiday on 19 Oct 2026.\n"
    blocks = parse_scanned(texts).blocks
    assert [b.text for b in blocks] == ["Republic Day on 26 January.", "Holiday on 19 Oct 2026."]


# --- short scans: the 12-real-word rule ----------------------------------------------------

BODY = (
    "In view of heavy rainfall and water on the roads, the University will close at 3 PM today. "
    "All classes after 3 PM are cancelled and students should leave the campus safely."
)


def test_one_page_scan_with_a_letterhead_line_has_no_letterhead_only_chunk():
    from app.services.rag.chunking.chunking import chunk_blocks, count_real_words

    text = f"Andivea Prodesh\n\nCIRCULAR\n{BODY}\n\nRegistrar\n"
    chunks = chunk_blocks(parse_scanned({1: text}).blocks)
    assert len(chunks) == 1
    assert all(count_real_words(c.content) >= 12 for c in chunks)
    assert chunks[0].section == "CIRCULAR" and "rainfall" in chunks[0].content


def test_page_with_only_a_logo_is_skipped():
    from app.services.rag.chunking.chunking import chunk_blocks

    texts = {1: f"CIRCULAR\n{BODY}\n", 2: 'ADC\na" DEMO COLLEGE\nDemo Nagar\n'}
    chunks = chunk_blocks(parse_scanned(texts).blocks)
    assert [c.page for c in chunks] == [1]


def test_real_scan_with_letterhead_and_body():
    from app.services.rag.chunking.chunking import chunk_blocks, count_real_words

    scan = build_scanned_pdf(
        [
            [
                "Demo Nagar",
                "",
                "CIRCULAR",
                "The college is closed on 19 October",
                "because of the cyclone. Classes move to 31 October, a Saturday.",
            ]
        ]
    )
    chunks = chunk_blocks(parse_pdf(scan, ocr=TesseractOcr()).blocks)
    assert chunks and all(count_real_words(c.content) >= 12 for c in chunks)
    assert "cyclone" in " ".join(c.content for c in chunks)


# --- ordinal dates misread by OCR (owner's Q4: Circular 10) --------------------------------


@pytest.mark.parametrize(
    ("raw", "fixed"),
    [
        # the exact misreads from Circular 10
        (
            'the last teaching day will now be 02"4 December 2026',
            "the last teaching day will now be 02 December 2026",
        ),
        ("Compensatory Teaching Day on 0274 December", "Compensatory Teaching Day on 02 December"),
        (
            "It is hereby informed that 0254 December 2026 (Wednesday)",
            "It is hereby informed that 02 December 2026 (Wednesday)",
        ),
        ("dated: 034 November 2026", "dated: 03 November 2026"),
        (
            '03"4 November 2026 (Tuesday) and 04t: November 2026',
            "03 November 2026 (Tuesday) and 04 November 2026",
        ),
        # normal ordinals
        ("instead of 01st December 2026 (Tuesday)", "instead of 01 December 2026 (Tuesday)"),
        ("on 02nd December", "on 02 December"),
        ("27th October 2026", "27 October 2026"),
        ("from 3rd Nov", "from 3 Nov"),
        ("on 21st september", "on 21 september"),
    ],
)
def test_ocr_ordinal_dates_are_repaired(raw, fixed):
    assert fix_ocr_ordinal_dates(raw) == fixed


@pytest.mark.parametrize(
    "text",
    [
        "2026 December",  # a year before a month
        "Circular 10/2026-27 18 November 2026",  # already clean
        "the 4th semester starts",  # an ordinal not before a month
        "Room 0274 is closed",  # digits not before a month
        "1874 December",  # not zero-padded: could be a year
        "45th December",  # not a day
        "Mayank and June",  # month words inside other words are not months
        "12 May 2026",
    ],
)
def test_other_numbers_are_left_alone(text):
    assert fix_ocr_ordinal_dates(text) == text


def test_ocr_lines_get_the_date_repair():
    assert _clean_ocr_line('last teaching day will now be 02"4 December 2026') == (
        "last teaching day will now be 02 December 2026"
    )


# --- D81: charts and pictures on a page with text ---------------------------------------------


class ChartPage:
    """A bar chart as Tesseract gets it: label, solid bar, value right of the bar."""

    width, height = 360, 150

    def __init__(self, values=(30, 39, 56)):
        self.values = values

    def to_image(self, resolution):
        from types import SimpleNamespace

        from PIL import Image, ImageDraw, ImageFont

        k = resolution / 72
        image = Image.new("RGB", (int(self.width * k), int(self.height * k)), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=11 * k)
        for i, value in enumerate(self.values):
            y = 20 + 40 * i
            draw.text((10 * k, y * k), f"Level {i + 1}", fill="black", font=font)
            bar = (90 * k, (y - 3) * k, (90 + 3 * value) * k, (y + 15) * k)
            draw.rectangle(bar, fill="#5b84b1")
            draw.text(((96 + 3 * value) * k, y * k), str(value), fill="black", font=font)
        return SimpleNamespace(original=image)


def test_a_chart_keeps_each_value_beside_its_label():
    from app.services.rag.extraction.parsing import _placed_text

    lines = _placed_text(TesseractOcr().words(ChartPage())).splitlines()
    assert lines == ["Level 1 | 30", "Level 2 | 39", "Level 3 | 56"]


def test_a_digit_standing_alone_in_a_chart_is_read():
    from app.services.rag.extraction.parsing import _placed_text

    lines = _placed_text(TesseractOcr().words(ChartPage((40, 9, 8)))).splitlines()
    assert lines == ["Level 1 | 40", "Level 2 | 9", "Level 3 | 8"]


def test_unsure_words_of_a_picture_are_left_out():
    head = "level\tpage\tblock\tpar\tline\tword\tleft\ttop\twidth\theight\tconf\ttext"
    line = "4\t1\t1\t1\t1\t0\t10\t20\t200\t30\t-1\t"
    good = "5\t1\t1\t1\t1\t1\t10\t22\t60\t20\t91.5\tLevel"
    noise = "5\t1\t1\t1\t1\t2\t90\t22\t60\t20\t12.0\t|l|"
    (word,) = ocr_module.tsv_words("\n".join([head, line, good, noise]), 0.5)
    assert (word["text"], word["x0"], word["top"], word["bottom"]) == ("Level", 5, 10, 25)
