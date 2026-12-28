"""Upload checks (SPEC B1): type by magic bytes, size, pages, file names."""

import io
import zipfile

import pytest

from app.services.documents.files import (
    DOCX_MIME,
    PDF_MIME,
    FileRejected,
    check_upload,
    clean_filename,
    detect_kind,
)
from tests.fixture_builder import Para, build_docx, build_pdf

MB = 1024 * 1024
PDF = build_pdf([[Para("Hello")]])
DOCX = build_docx([("p", "Hello")])


def check(data: bytes, name: str, *, max_bytes: int = 20 * MB, max_pages: int = 300):
    return check_upload(data, name, max_bytes=max_bytes, max_pages=max_pages)


def rejected(data: bytes, name: str, **kw) -> FileRejected:
    with pytest.raises(FileRejected) as info:
        check(data, name, **kw)
    return info.value


def test_pdf_and_docx_are_accepted():
    pdf = check(PDF, "notice.pdf")
    assert (pdf.kind, pdf.mime_type, pdf.page_count) == ("pdf", PDF_MIME, 1)
    docx = check(DOCX, "handbook.docx")
    assert (docx.kind, docx.mime_type) == ("docx", DOCX_MIME)
    assert len(pdf.sha256) == 64


def test_extension_case_does_not_matter():
    assert check(PDF, "NOTICE.PDF").kind == "pdf"


@pytest.mark.parametrize(
    ("data", "name"),
    [
        (b"MZ\x90\x00 windows program", "notes.pdf"),  # an .exe renamed to .pdf
        (b"<html><script>alert(1)</script></html>", "notes.pdf"),
        (b"plain text", "notes.docx"),
        (b"\x89PNG\r\n\x1a\n....", "photo.pdf"),
    ],
)
def test_type_comes_from_magic_bytes_not_the_name(data, name):
    assert rejected(data, name).status_code == 415


def test_a_zip_that_is_not_a_word_file_is_refused():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    assert detect_kind(buf.getvalue()) is None
    assert rejected(buf.getvalue(), "x.docx").code == "unsupported_file_type"


def test_a_zip_bomb_is_refused_before_unpacking():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("word/document.xml", "<x/>")
        z.writestr("word/bomb.xml", b"\0" * (201 * MB))  # compresses to ~200 KB
    assert len(buf.getvalue()) < 2 * MB
    assert detect_kind(buf.getvalue()) is None


def _docx_unpacking_to(size: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("word/document.xml", b"<x/>" + b" " * size)
    return buf.getvalue()


def test_a_docx_that_unpacks_to_more_than_30_mb_is_refused():
    # 9C Q7: 200 MB of XML could crash the 512 MB worker again and again
    assert detect_kind(_docx_unpacking_to(31 * MB)) is None
    assert detect_kind(_docx_unpacking_to(29 * MB)) == "docx"


def test_name_must_match_the_content():
    error = rejected(PDF, "handbook.docx")
    assert (error.status_code, error.code) == (415, "file_type_mismatch")
    assert rejected(DOCX, "notice.pdf").code == "file_type_mismatch"
    assert rejected(PDF, "notice").code == "file_type_mismatch"


def test_too_large_is_413():
    big = b"%PDF-1.4\n" + b"0" * (20 * MB)
    error = rejected(big, "big.pdf")
    assert (error.status_code, error.code) == (413, "file_too_large")
    assert "20 MB" in error.message


def test_exactly_the_limit_is_not_too_large():
    # 20 MB of a broken PDF passes the size check and fails later as unreadable.
    exact = b"%PDF-1.4\n" + b"0" * (20 * MB - 9)
    assert rejected(exact, "x.pdf").code == "unreadable_file"


def test_empty_file_is_refused():
    assert rejected(b"", "x.pdf").code == "empty_file"


def test_more_than_300_pages_is_refused():
    pdf_301 = build_pdf([[Para(f"Page {i}")] for i in range(301)])
    error = rejected(pdf_301, "long.pdf")
    assert (error.status_code, error.code) == (422, "too_many_pages")
    assert "301" in error.message


def test_exactly_300_pages_is_fine():
    pdf_300 = build_pdf([[Para(f"Page {i}")] for i in range(300)])
    assert check(pdf_300, "long.pdf").page_count == 300


def test_page_limit_comes_from_settings():
    assert rejected(build_pdf([[], [], []]), "x.pdf", max_pages=2).code == "too_many_pages"


def test_docx_page_count_comes_from_word_metadata():
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(DOCX)) as src, zipfile.ZipFile(buf, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "docProps/app.xml":
                data = b"<Properties><Pages>301</Pages></Properties>"
            dst.writestr(item, data)
    assert rejected(buf.getvalue(), "x.docx").code == "too_many_pages"


def test_broken_pdf_is_unreadable_not_a_crash():
    error = rejected(b"%PDF-1.4\nthis is not really a pdf", "x.pdf")
    assert (error.status_code, error.code) == (422, "unreadable_file")


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("../../etc/passwd.pdf", "passwd.pdf"),
        ("C:\\Users\\me\\Desktop\\rules.pdf", "rules.pdf"),
        ("", "upload"),
        (None, "upload"),
        ("a" * 300 + ".pdf", "a" * 255),
        ("notes\x00.pdf", "notes.pdf"),  # review P-BE2: Postgres refuses NUL (was a 500)
        ("line\nbreak\x7f.pdf", "linebreak.pdf"),
    ],
)
def test_file_names_lose_their_folders(raw, clean):
    assert clean_filename(raw) == clean


def _docx_with_damaged_page_count() -> bytes:
    """A real DOCX whose docProps/app.xml entry fails its CRC check when read."""
    src = zipfile.ZipFile(io.BytesIO(DOCX))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        for item in src.infolist():
            if item.filename != "docProps/app.xml":
                z.writestr(item.filename, src.read(item.filename))
        z.writestr("docProps/app.xml", b"<Properties><Pages>3</Pages></Properties>")
    data = bytearray(out.getvalue())
    at = data.index(b"<Pages>3")
    data[at + 7] = ord("4")  # the stored bytes no longer match the CRC
    return bytes(data)


def test_a_docx_with_a_damaged_entry_is_refused_not_a_crash():
    # Review P-BE2: zipfile raised BadZipFile ("Bad CRC-32") and the upload answered 500
    error = rejected(_docx_with_damaged_page_count(), "notes.docx")
    assert (error.status_code, error.code) == (422, "unreadable_file")
