"""OCR for scanned pages (SPEC C6). Uses the real Tesseract program (installed in the Docker
image and in CI) on small generated scans, plus fakes for the error paths."""

import subprocess

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from pydantic import ValidationError

from app.core.config import Settings
from app.ingest import ocr as ocr_module
from app.ingest.ocr import OcrError, TesseractOcr, make_ocr
from app.ingest.parsing import (
    NO_TEXT,
    NO_TEXT_AFTER_OCR,
    ParseError,
    parse_document,
    parse_pdf,
)
from app.services.files import PDF_MIME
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
