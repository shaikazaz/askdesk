"""CSV files that are safe to open in Excel or Google Sheets (SPEC G3, H2).

A cell that starts with = + - @ (or a tab / carriage return) can run as a formula when the
file is opened: "=HYPERLINK(...)" in a student's question would become a live link in a
staff member's spreadsheet (CSV injection). Such cells get a leading apostrophe, which
spreadsheets show as plain text. Everything else is written unchanged.
"""

import csv
import io
from collections.abc import Iterable, Sequence

FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: object) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_START) else text


def to_csv(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([safe_cell(h) for h in header])
    for row in rows:
        writer.writerow([safe_cell(v) for v in row])
    return out.getvalue()
