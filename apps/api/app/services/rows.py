"""Table rows as records: the cells, the title and the page of every row (DECISIONS D83, D86).

The reader stores a row as one line, "Details: Last Day of Teaching, Date: 30.11.2026, Day:
Monday" (ingest/parsing.py). Here it becomes a record again, with the title it stands under
("Odd Semester - AY 2026-27"), so code can look facts up instead of guessing from text."""

import calendar
import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.services.datecheck import _MONTHS, find_dates
from app.services.search import SearchHit

_CELL = re.compile(r",\s+(?=[^,:]{1,70}:\s)")
SERIAL = re.compile(r"^\d{1,4}\s*[.)]?$")
WORD = re.compile(r"[a-z0-9]+")
WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_TWO_DATES = re.compile(r"(\d{1,2}[./-]\d{1,2}[./-]\d{4})\s+(?=\d{1,2}[./-]\d{1,2}[./-]\d{4})")
_TWO_DAYS = re.compile(rf"\b({WEEKDAY})\s+(?={WEEKDAY}\b)", re.I)
ODD_EVEN = re.compile(r"\b(odd|even)\b", re.I)
_MAX_TITLE = 100
# "Earlier Date" beside "Revised Date", "Printed as" beside "Read as": no longer the date
_OLD_COLUMN = re.compile(
    r"\b(?:earlier|old|existing|original(?:ly)?|previous(?:ly)?|printed|superseded|instead)\b", re.I
)

# D98: how sure a date is, said once in the title of a table for all of its rows
UNSURE = re.compile(r"\b(tentative|provisional)\b", re.I)
_MONTH_AND_YEAR = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(20\d\d)\b", re.I
)
_WITH_YEAR = re.compile(r"\bsem\w*\b.*\b20\d\d\s*[-\u2010-\u2015/]\s*(?:20)?\d\d\b", re.I)
_WRONG_YEAR = 60  # days: "31.12.2026 to 01.01.2026" ends on the next day, in the next year


def last_day(days: Sequence[dt.date]) -> dt.date:
    """The last day of an event. A printed end before the start is a misprint: when the same day
    of the next year comes soon after the start, that is the day meant (D98). It only decides
    whether the event belongs to the days asked for; the answer shows the date as printed."""
    first, last = days[0], days[-1]
    if last < first and (last.month, last.day) != (2, 29):
        moved = last.replace(year=last.year + 1)
        if 0 <= (moved - first).days <= _WRONG_YEAR:
            return moved
    return max(days)


def old_and_new(row: "Row") -> tuple[dt.date, ...]:
    """(first day before, first day now) of a row with an "Earlier" and a "Revised" date."""
    old = [f.day for k, v in row.cells.items() if _OLD_COLUMN.search(k) for f in find_dates(v)]
    new = [f.day for k, v in row.cells.items() if not _OLD_COLUMN.search(k) for f in find_dates(v)]
    return (old[0], new[0]) if old and new else ()


def plain(text: str) -> str:
    return " ".join(WORD.findall(text.lower().replace("&", " and ")))


def semester_of(text: str) -> str | None:
    named = {m.lower() for m in ODD_EVEN.findall(text or "")}
    return named.pop() if len(named) == 1 else None


def cells_of(line: str) -> dict[str, str]:
    """{"Name of the Event": "NSS Day", "Day": "Thursday"} of a table row as it is stored
    (ingest/parsing.py); {} for a line that is no row."""
    cells = {}
    for part in _CELL.split(line.strip()):
        name, sep, value = part.partition(": ")
        if not sep or not name.strip() or not value.strip():
            return {}
        cells[name.strip()] = value.strip()
    return cells if len(cells) > 1 else {}


def spans(value: str) -> str:
    return _TWO_DAYS.sub(r"\1 to ", _TWO_DATES.sub(r"\1 to ", value))


@dataclass(frozen=True)
class Row:
    hit: SearchHit
    text: str
    cells: dict[str, str] = field(hash=False)
    under: str = ""  # the title of its table

    @property
    def day(self) -> dt.date:
        found = find_dates(self.text)
        return found[0].day if found else dt.date.max

    @property
    def days(self) -> tuple[dt.date, ...]:
        """Its dates, without the ones a correction replaces (when it prints the new ones)."""
        old = " ".join(v for k, v in self.cells.items() if _OLD_COLUMN.search(k))
        valid = " ".join(v for k, v in self.cells.items() if not _OLD_COLUMN.search(k))
        text = valid if old and find_dates(old) and find_dates(valid) else self.text
        return tuple(d.day for d in find_dates(text))

    def line(self, without: str = "") -> str:
        """The row as an answer line: "National Youth Day: 12.01.2027, Tuesday". With several
        columns of dates each one is named: "Ugadi: Printed as 08.04.2027, Read as 07.04.2027"."""
        dated = [k for k, v in self.cells.items() if find_dates(v)]
        values = [
            f"{k} {spans(v)}" if len(dated) > 1 and k in dated else spans(v)
            for k, v in self.cells.items()
            if not SERIAL.match(v) and plain(v) != plain(without)
        ]
        line = f"{values[0]}: {', '.join(values[1:])}" if len(values) > 1 else "".join(values)
        return f"{line} ({self.status})" if self.status else line

    @property
    def status(self) -> str:
        """ "tentative", when only the title of its table says so (D98)."""
        said = None if UNSURE.search(self.text) else UNSURE.search(self.title)
        return said[1].lower() if said else ""

    @property
    def title(self) -> str:
        return self.under or self.hit.chunk.section or ""

    @property
    def period(self) -> tuple[dt.date, dt.date] | None:
        """Its first and last day; for a row that prints only "November 2026 (3rd week)" the
        whole month (D98). None: it does not say when."""
        if days := self.days:
            return days[0], last_day(days)
        months = [
            (int(m[2]), _MONTHS[m[1].lower()])
            for v in self.cells.values()
            for m in _MONTH_AND_YEAR.finditer(v)
        ]
        if not months:
            return None
        (first_year, first), (last_year, last) = min(months), max(months)
        end = calendar.monthrange(last_year, last)[1]
        return dt.date(first_year, first, 1), dt.date(last_year, last, end)

    @property
    def about(self) -> str:
        """Its text with the titles it stands under."""
        return f"{self.hit.document.title} {self.hit.chunk.section or ''} {self.under} {self.text}"

    @property
    def name(self) -> str:
        """What the row is about: its first cell in words."""
        return next(
            (v for v in self.cells.values() if not SERIAL.match(v) and not find_dates(v)), ""
        )

    @property
    def semester(self) -> str | None:
        return (
            # D98: "Commencement of Odd Semester AY 2027-28" at the end of the even semester
            (_WITH_YEAR.search(self.name) and semester_of(self.name))
            or semester_of(self.under)
            or semester_of(self.hit.chunk.section or "")
            or semester_of(self.hit.document.title or "")
        )

    @property
    def table(self) -> tuple:
        """Rows of one table have the same one, also over a page break."""
        first = next(iter(self.cells), "")
        return self.hit.document.id, self.under or self.hit.chunk.section, first


def rows_of(hits: Sequence[SearchHit]) -> list[Row]:
    """Every row of one document once (neighbouring pieces share a row), each with the title
    line above it. A sentence with a date is a row without cells: other code compares dates."""
    rows: list[Row] = []
    seen: set[tuple[str, str]] = set()
    for hit in hits:
        under, columns = "", None
        for line in hit.chunk.content.splitlines():
            cells = cells_of(line)
            if not cells:
                if find_dates(line):
                    if (line, "") not in seen:
                        seen.add((line, ""))
                        rows.append(Row(hit, line, {}, under))
                elif len(line) <= _MAX_TITLE and not re.match(r"\s*note\b", line, re.I):
                    under, columns = line.strip(), None
                continue
            first = next(iter(cells))
            if columns is not None and first != columns:
                under = ""  # another table with no title of its own
            columns = first
            if (line, under) not in seen:
                seen.add((line, under))
                rows.append(Row(hit, line, cells, under))
    return rows
