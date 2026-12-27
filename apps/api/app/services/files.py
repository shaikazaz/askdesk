"""Upload checks (SPEC B1): the file type comes from its first bytes, not from its name.

A renamed .exe, an HTML page called notes.pdf or a zip bomb called notes.docx is refused
before it is stored.
"""

import hashlib
import io
import re
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

import pdfplumber

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
KIND_MIME = {"pdf": PDF_MIME, "docx": DOCX_MIME}
MIME_KIND = {v: k for k, v in KIND_MIME.items()}

# Zip bomb guard for DOCX: a real document unpacks to far less than this. 30 MB (was 200,
# 9C Q7): python-docx holds the whole XML tree in memory, and the worker has 512 MB.
_MAX_DOCX_UNPACKED = 30 * 1024 * 1024
_MAX_DOCX_ENTRIES = 5000
_PAGES = re.compile(rb"<Pages>(\d+)</Pages>")


class FileRejected(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CheckedFile:
    data: bytes
    kind: str  # "pdf" | "docx"
    mime_type: str
    sha256: str
    page_count: int | None  # None when a DOCX does not say (Word stores it, others may not)
    filename: str


def detect_kind(data: bytes) -> str | None:
    """'pdf', 'docx' or None, from the magic bytes (and, for DOCX, the zip's contents)."""
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04") and _looks_like_docx(data):
        return "docx"
    return None


def _looks_like_docx(data: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
            if len(infos) > _MAX_DOCX_ENTRIES:
                return False
            if sum(i.file_size for i in infos) > _MAX_DOCX_UNPACKED:
                return False
            names = {i.filename for i in infos}
    except (zipfile.BadZipFile, ValueError):
        return False
    return "[Content_Types].xml" in names and "word/document.xml" in names


def clean_filename(name: str | None) -> str:
    """Only the last part of the name (no folders), at most 255 characters, no control
    characters (review P-BE2: a NUL in the name made Postgres refuse the row: a 500)."""
    base = PureWindowsPath(PurePosixPath(name or "").name).name
    base = "".join(ch for ch in base if ch >= " " and ch != "\x7f").strip()
    return (base or "upload")[:255]


def unreadable_pdf(exc: Exception) -> str:
    """D106: what is wrong with a PDF that does not open, and what the person can do."""
    reasons = (exc, exc.__cause__, exc.__context__, *exc.args)
    names = {type(e).__name__ for e in reasons}
    if names & {"PDFPasswordIncorrect", "PDFEncryptionError"}:
        return (
            "This PDF could not be read: it is password-protected. Save a copy without the "
            "password and upload that."
        )
    return (
        "This PDF could not be read. It may be damaged. Open it on your computer, save or print "
        "it as a new PDF and upload that."
    )


def count_pages(data: bytes, kind: str) -> int | None:
    if kind == "pdf":
        try:
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                return len(pdf.pages)
        except Exception as exc:  # pdfminer raises many types for broken or locked files
            raise FileRejected(422, "unreadable_file", unreadable_pdf(exc)) from exc
    # DOCX has no fixed pages; Word saves its own count in docProps/app.xml.
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            app_xml = z.read("docProps/app.xml")
    except KeyError:
        return None
    except (zipfile.BadZipFile, zlib.error, EOFError, ValueError) as exc:
        # review P-BE2: a damaged entry (bad CRC, broken compression) was a 500
        raise FileRejected(
            422, "unreadable_file", "We couldn't read this DOCX. It may be damaged."
        ) from exc
    found = _PAGES.search(app_xml)
    return int(found.group(1)) if found else None


def check_upload(
    data: bytes, filename: str | None, *, max_bytes: int, max_pages: int
) -> CheckedFile:
    """Every B1 check except the duplicate check (that one needs the database)."""
    if len(data) > max_bytes:
        raise FileRejected(
            413, "file_too_large", f"The file is too large. The limit is {max_bytes // 2**20} MB."
        )
    if not data:
        raise FileRejected(422, "empty_file", "The file is empty.")
    kind = detect_kind(data)
    if kind is None:
        raise FileRejected(415, "unsupported_file_type", "Only PDF and DOCX files are accepted.")
    name = clean_filename(filename)
    if PurePosixPath(name.lower()).suffix != f".{kind}":
        raise FileRejected(
            415,
            "file_type_mismatch",
            f"The file name must end in .{kind}, because the file is a {kind.upper()}.",
        )
    pages = count_pages(data, kind)
    if pages is not None and pages > max_pages:
        raise FileRejected(
            422, "too_many_pages", f"The file has {pages} pages. The limit is {max_pages}."
        )
    return CheckedFile(
        data=data,
        kind=kind,
        mime_type=KIND_MIME[kind],
        sha256=hashlib.sha256(data).hexdigest(),
        page_count=pages,
        filename=name,
    )
