"""SPEC C6 check: do the sample documents need OCR or table parsing?

Prints only counts per file (pages, pages with no selectable text, tables found), never
the text itself, so it is safe to run on private files.

    docker compose run --rm --no-deps -v "${PWD}/private/samples:/samples:ro" api \
        python scripts/inspect_samples.py /samples
"""

import io
import sys
from dataclasses import dataclass
from pathlib import Path

import docx
import pdfplumber


@dataclass
class Report:
    name: str
    kind: str
    pages: int | None
    pages_without_text: int
    tables: int
    error: str = ""

    def line(self) -> str:
        if self.error:
            return f"{self.name}: ERROR {self.error}"
        pages = "-" if self.pages is None else str(self.pages)
        return (
            f"{self.name}: {self.kind} pages={pages} "
            f"pages_without_text={self.pages_without_text} tables={self.tables}"
        )


def inspect_file(path: Path) -> Report:
    data = path.read_bytes()
    try:
        if path.suffix.lower() == ".pdf":
            empty = tables = 0
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                pages = len(pdf.pages)
                for page in pdf.pages:
                    if not (page.extract_text() or "").strip():
                        empty += 1
                    tables += len(page.find_tables())
                    page.close()
            return Report(path.name, "pdf", pages, empty, tables)
        document = docx.Document(io.BytesIO(data))
        return Report(path.name, "docx", None, 0, len(document.tables))
    except Exception as exc:
        return Report(path.name, path.suffix.lower().lstrip("."), None, 0, 0, type(exc).__name__)


def main(folder: str) -> int:
    files = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in (".pdf", ".docx"))
    if not files:
        print(f"No PDF or DOCX files in {folder}")
        return 1
    reports = [inspect_file(p) for p in files]
    for r in reports:
        print(r.line())
    pdf_pages = sum(r.pages or 0 for r in reports if r.kind == "pdf")
    empty = sum(r.pages_without_text for r in reports)
    print(
        f"TOTAL: files={len(reports)} pdf_pages={pdf_pages} pages_without_text={empty} "
        f"files_with_tables={sum(1 for r in reports if r.tables)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "/samples"))
