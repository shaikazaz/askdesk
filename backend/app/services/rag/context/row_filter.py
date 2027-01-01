"""Which table rows does a question ask for? (DECISIONS D103)

A table is data, and choosing rows is work for Python: an AI forgets rows and adds wrong ones.
A row is stored as one line, "Event: Exam, Date: 01.05.2027, Day: Saturday". Here it becomes a
`Record`, and `choose_rows` picks the records that meet the conditions in the question:

- a group: the value of a column that stands in several rows ("Department of Physics");
- "words in quotes";
- a label that the document prints in brackets, in the row or in the title of its table:
  "(Tentative)", "(Online)", "(Regular)";
- a period: "between 11 and 16 February 2027", "in February 2027", "August to December".

There is no list of names, labels or events here: every value is read from the table itself.
"""

import calendar
import datetime as dt
import re
import uuid
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from app.models import Chunk
from app.services.rag.grounding.datecheck import find_dates
from app.services.rag.retrieval.search import ROW_MARKER

EMPTY = "-"  # an empty cell

_DATE = r"\d{1,2}[./-]\d{1,2}[./-]\d{4}"
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
# a cell "05.10.2026 08.10.2026" is printed on two lines: the first and the last day
_FROM_TO = re.compile(rf"({_DATE})\s+(?={_DATE})|\b({_WEEKDAY})\s+(?={_WEEKDAY}\b)", re.I)
_ONLY_WEEKDAYS = re.compile(rf"{_WEEKDAY}(?:\W+(?:to\W+)?{_WEEKDAY})*", re.I)
_ROW_NUMBER = re.compile(r"\d+\s*[.)]?")

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH_NAME = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
_YEAR = r"(?:,?\s+(20\d\d)\b(?!\s*[-\u2013/]\s*\d))?"
_TO = r"\s*(?:to|till|until|through|and|-|\u2013|\u2014)\s*"
_MONTH = re.compile(rf"\b{_MONTH_NAME}{_YEAR}", re.I)
# "may" is a month only after such a word: "students may apply"
_BEFORE_MAY = re.compile(
    r"(?:\b(?:in|of|during|from|to|and|till|until|between)|\d|-|\u2013)\s*$", re.I
)
_MONTH_RANGE = re.compile(
    rf"\bbetween\s+{_MONTH_NAME}{_YEAR}\s+and\s+{_MONTH_NAME}{_YEAR}"
    rf"|\b{_MONTH_NAME}{_YEAR}\s*(?:to|till|until|through|-|\u2013)\s*{_MONTH_NAME}{_YEAR}",
    re.I,
)
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_DAY_RANGE = re.compile(
    rf"(\bbetween\s+)?(?<![\d.]){_DAY}(?:\s+(?:of\s+)?{_MONTH_NAME}{_YEAR})?({_TO})"
    rf"{_DAY}\s+(?:of\s+)?{_MONTH_NAME}{_YEAR}",
    re.I,
)
_MONTH_FIRST = re.compile(rf"\b{_MONTH_NAME}\s+{_DAY}(?!\d)", re.I)
# "events of December even if they continue into January": January is no month asked for
_ONLY_AN_END = re.compile(
    r"\b(?:into|(?:continu|extend|end|finish|last|run)\w*\s+(?:in|on|to|until|till))\s+$", re.I
)
_ACADEMIC_YEAR = re.compile(r"\b20\d\d\s*[-\u2013/]\s*(?:20)?\d\d\b")

_QUOTED = re.compile('["\u201c]([^"\u201c\u201d]{3,60})["\u201d]')
_LABEL = re.compile(r"\(([^\W\d_]{4,20}(?:\s[^\W\d_]{2,20})?)\)")
# D108: "final-semester students" does not name the label "(Final)" of another table
_JOINED_WORDS = re.compile(r"\b\w+(?:-\w+)+\b")
_BRACKETS = re.compile(r"\([^()]*\)")
_SMALL_WORDS = frozenset(("of", "and", "the", "for", "in", "a", "an", "to", "or"))
_IN_EVERY_TABLE = frozenset(("name", "date", "day", "number", "title"))  # say nothing about it
# "list ...", "which events ...": the answer is every row that fits, not one of them
_ASKS_ALL = re.compile(
    r"\b(?:all|every|each|list|complete)\b|\bwhat\s+are\b"
    r"|\b(?:which|what)\s+(?:\w+\s+){0,2}?\w{3,}s\s+"
    r"(?:are|were|have|do|does|did|will|can|fall|take|happen|in|on|by|of|between)\b",
    re.I,
)

Period = tuple[dt.date, dt.date]


def plain(text: str) -> str:
    """ "Office of Dean-Research" -> " office of dean research ", to compare whole words."""
    return f" {' '.join(re.findall(r'[^\W_]+', text.lower().replace('&', ' and ')))} "


def asks_for_all(question: str) -> bool:
    return bool(_ASKS_ALL.search(question))


# --- a row as a record ------------------------------------------------------------------------


def is_row(chunk) -> bool:
    """A single table row, stored beside the piece that holds the whole table (SPEC D9)."""
    return ROW_MARKER in (chunk.embed_text or "")


def columns_of(chunk) -> list[str]:
    return chunk.embed_text.split(ROW_MARKER, 1)[1].split("\n", 1)[0].strip().split(", ")


def table_title(chunk) -> str:
    """The heading of the table, the last part of the row's first line: "Odd Semester"."""
    return chunk.embed_text.split("\n", 1)[0].rsplit(" \u00b7 ", 1)[-1].strip()


def from_to(cell: str) -> str:
    """ "05.10.2026 08.10.2026" -> "05.10.2026 to 08.10.2026"."""
    return _FROM_TO.sub(lambda m: f"{m[1] or m[2]} to ", cell)


def cells_of(line: str, columns: Sequence[str]) -> list[str] | None:
    """The cells of a stored row, an empty one as "-"; None when the line is no such row. The
    reader leaves an empty cell out: "Event: Hostel Day, Date: April 2027" has no "Day"."""
    pattern = "".join(rf"(?:(?:^|, ){re.escape(c)}: (.*?))?" for c in columns)
    match = re.fullmatch(pattern, line.strip(), re.S)
    if match is None or sum(v is not None for v in match.groups()) < min(2, len(columns)):
        return None
    return [from_to((v or "").strip()) or EMPTY for v in match.groups()]


def row_values(line: str, columns: Sequence[str]) -> str | None:
    """ "Event: Exam, Date: 01.05.2027 03.05.2027" -> "Exam | 01.05.2027 to 03.05.2027"."""
    cells = cells_of(line, columns)
    return None if cells is None else " | ".join(cells)


@dataclass(frozen=True)
class Record:
    """One table row."""

    id: uuid.UUID
    page: int | None
    table: str  # the title of its table
    columns: tuple[str, ...]
    cells: tuple[str, ...]

    @property
    def text(self) -> str:
        return " | ".join(self.cells)

    @property
    def facts(self) -> list[str]:
        """What a reader wants of it: no row number, no weekday, no empty cell."""
        cells = self.cells[1:] if _ROW_NUMBER.fullmatch(self.cells[0]) else self.cells
        return [c for c in cells if c != EMPTY and not _ONLY_WEEKDAYS.fullmatch(c)]

    @property
    def name(self) -> str:
        return next(iter(self.facts), "")

    @property
    def period(self) -> Period | None:
        """Its first and last day; "April 2027" is the whole month. A last day before the first
        one is a misprint: then only the first day counts."""
        days = [d.day for d in find_dates(self.text)]
        if days:
            return days[0], max(days[0], days[-1])
        # a day that does not exist (31.09.2027) still belongs to its month
        printed = [
            (int(m), int(y)) for m, y in re.findall(r"\d[./-](\d\d?)[./-](20\d\d)", self.text)
        ]
        months = [(m, y) for m, y in printed if 1 <= m <= 12]
        months += [(_month(m[1]), int(m[2])) for m in _MONTH.finditer(self.text) if m[2]]
        if not months:
            return None
        return _whole(*months[0])[0], _whole(*months[-1])[1]


def records_of(rows: Iterable[tuple[str, Chunk]]) -> list[Record]:
    out = []
    for line, chunk in rows:
        columns = columns_of(chunk)
        if cells := cells_of(line, columns):
            out.append(
                Record(chunk.id, chunk.page, table_title(chunk), tuple(columns), tuple(cells))
            )
    return out


# --- the period in a question -----------------------------------------------------------------


def _month(name: str) -> int:
    return _MONTHS.index(name[:3].lower()) + 1


def _whole(month: int, year: int) -> Period:
    last = calendar.monthrange(year, month)[1]
    return dt.date(year, month, 1), dt.date(year, month, last)


def _is_month(match: re.Match[str], text: str) -> bool:
    return match[1].lower() != "may" or bool(match[2] or _BEFORE_MAY.search(text[: match.start()]))


def months_in(text: str) -> set[int]:
    """The months a text names; "between August and December" is all five."""
    months = {_month(m[1]) for m in _MONTH.finditer(text) if _is_month(m, text)}
    for m in _MONTH_RANGE.finditer(text):
        first, last = (_month(g) for g in m.groups() if g and g[0].isalpha())
        months |= {(first + i - 1) % 12 + 1 for i in range((last - first) % 12 + 1)}
    return months


def days_asked(question: str, years: Iterable[int] = ()) -> list[Period]:
    """ "between 11 and 16 February 2027" -> that period. years: where the question names none."""
    text = question
    for found in reversed(find_dates(question)):  # 11.02.2027 -> 11 feb 2027
        day = f"{found.day.day} {_MONTHS[found.day.month - 1]} {found.day.year}"
        text = text[: found.start] + day + text[found.end :]
    text = _MONTH_FIRST.sub(r"\2 \1", text)
    out = []
    for m in _DAY_RANGE.finditer(text):
        between, day1, month1, year1, joined, day2, month2, year2 = m.groups()
        if joined.strip().lower() == "and" and not between:
            continue  # "on 11 and 16 February": two days
        last_month = _month(month2)
        first_month = _month(month1) if month1 else last_month
        for year in [int(year2)] if year2 else sorted(years):
            start = int(year1) if year1 else year - (first_month > last_month)
            try:
                period = (
                    dt.date(start, first_month, int(day1)),
                    dt.date(year, last_month, int(day2)),
                )
            except ValueError:
                continue
            if period[0] <= period[1]:
                out.append(period)
    return out


def months_asked(question: str, years: Iterable[int] = ()) -> list[Period]:
    """The whole months a question names. A month without a year takes the year the question
    names, else every year of the table ("AY 2026-27" names no single year)."""
    text = _ACADEMIC_YEAR.sub(" ", question)
    named = sorted({int(y) for y in re.findall(r"\b20\d\d\b", text)})
    years = named or sorted(years)
    out: list[Period] = []
    for m in _MONTH_RANGE.finditer(text):
        month1, year1, month2, year2 = [g for g in m.groups()[:4]] if m[1] else m.groups()[4:]
        first, last = _month(month1), _month(month2)
        for year in [int(year2)] if year2 else years:
            start = int(year1) if year1 else year - (first > last)
            out.append((_whole(first, start)[0], _whole(last, year)[1]))
    text = _MONTH_RANGE.sub(" ", text)
    single = [m for m in _MONTH.finditer(text) if _is_month(m, text)]
    starts = [m for m in single if not _ONLY_AN_END.search(text[: m.start()])]
    for m in starts if out or starts else single:
        out += [_whole(_month(m[1]), y) for y in ([int(m[2])] if m[2] else years)]
    return out


def in_months(line: str, months: set[int]) -> bool:
    """Does the row print a date in one of these months?"""
    numbers = {int(m) for m in re.findall(r"\b\d{1,2}[./-](\d{1,2})[./-](?:20)?\d{2}\b", line)}
    numbers |= {int(m) for m in re.findall(r"\b20\d{2}-(\d{2})-\d{2}\b", line)}
    return bool(months & (numbers | months_in(line)))


# --- choosing ---------------------------------------------------------------------------------


@dataclass
class Chosen:
    wanted: set[uuid.UUID] = field(default_factory=set)  # rows the AI must read
    left_out: set[uuid.UUID] = field(default_factory=set)  # the other rows of those tables
    fits: list[Record] = field(default_factory=list)  # rows that meet every condition
    around: list[Record] = field(default_factory=list)  # they started before the period
    whole_tables: list[str] = field(default_factory=list)  # their title carries the label
    names: list[str] = field(default_factory=list)  # the conditions, for the note to the AI
    is_list: bool = False  # the question asks for all rows and names no other condition


def _names_of(value: str, column: str) -> list[str]:
    """How a question may say a cell: completely, or without the words of its column
    ("Electronics and Communication Engineering" in the column "Department"). Two words or
    more: one word ("Monday", "Yes") says too little."""
    words = plain(value).split()
    short = [w for w in words if w not in plain(column).split()]
    while short and short[0] in _SMALL_WORDS:
        short.pop(0)
    return [f" {' '.join(w)} " for w in (words, short) if len(set(w) - _SMALL_WORDS) >= 2]


def _groups(asked: str, columns: Sequence[str], rows: Sequence[Record]) -> set[str]:
    """The cells that stand in several rows and that the question names. When it names a longer
    cell of that column ("International Conference on Robots"), that one thing is meant and not
    the group "International Conference"."""
    out: set[str] = set()
    for i, column in enumerate(columns):
        times = Counter(r.cells[i] for r in rows if r.cells[i] != EMPTY)
        ways = {cell: _names_of(_BRACKETS.sub(" ", cell), column) for cell in times}
        named = {cell: names for cell, names in ways.items() if any(n in asked for n in names)}
        for cell, (whole, *_) in named.items():
            longer = any(whole in other[0] and whole != other[0] for other in named.values())
            if times[cell] > 1 and not longer:
                out.add(cell)
    return out


def _quoting(rows: Sequence[Record], quoted: Sequence[str]) -> list[Record]:
    """The rows with a quoted word: in the name, else anywhere ("Office of Dean-Research" is no
    event with "Research" in its title)."""
    named = [r for r in rows if any(q[:-1] in plain(r.name) for q in quoted)]
    return named or [r for r in rows if any(q[:-1] in plain(r.text) for q in quoted)]


def _labels(text: str, asked: str) -> set[str]:
    """The labels in brackets that the question names too."""
    found = (m[1] for m in _LABEL.finditer(text) if not _ONLY_WEEKDAYS.fullmatch(m[1]))
    return {label for label in found if plain(label) in asked}


def _in(record: Record, periods: Sequence[Period]) -> bool:
    own = record.period
    return own is not None and any(own[0] <= last and first <= own[1] for first, last in periods)


def _starts_in(record: Record, periods: Sequence[Period]) -> bool:
    """An event belongs to the period in which it starts, also when it ends later."""
    return record.period is not None and any(a <= record.period[0] <= b for a, b in periods)


def _stems(text: str) -> set[str]:
    return {w.rstrip("s") for w in plain(text).split() if len(w) >= 4} - _IN_EVERY_TABLE


def choose_rows(question: str, records: Sequence[Record], title: str = "") -> Chosen:
    """The rows of one document that the question asks for. title: of the document."""
    out = Chosen()
    asked, wants_all = plain(question), asks_for_all(question)
    label_words = plain(_JOINED_WORDS.sub(" ", question))
    quoted = [plain(q) for q in _QUOTED.findall(question)]
    years = {day.year for r in records if r.period for day in r.period}
    days = days_asked(question, years)
    periods = days or months_asked(question, years)

    tables: dict[tuple, list[Record]] = {}
    for record in records:
        tables.setdefault((record.table, record.columns), []).append(record)
    by_name: list[Record] = []  # rows that a group, a quote or a label names
    dated: list[Record] = []  # rows that only the period names
    left_out: set[uuid.UUID] = set()
    labels: set[str] = set()
    for (heading, columns), rows in tables.items():
        groups = _groups(asked, columns, rows)
        on_table = _labels(heading, label_words)
        on_rows = {label for r in rows for label in _labels(r.text, label_words)}
        labels |= on_table | on_rows
        conditions = [
            [r for r in rows if groups & set(r.cells)],
            _quoting(rows, quoted),
            rows if on_table else [r for r in rows if _labels(r.text, label_words)],
        ]
        met = [c for c in conditions if c]
        found = [r for r in rows if all(r in c for c in met)] or [r for c in met for r in c]
        found = list(dict.fromkeys(found)) if met else []
        if found:
            now = [r for r in found if _in(r, periods)]
            by_name += now or found
            if wants_all and (now or len(found) > 1):  # else other rows may matter too
                left_out |= {r.id for r in rows} - {r.id for r in now or found}
            out.fits += now if periods else found
            out.names += [*groups, *quoted, *on_rows]
            if on_table and len(now if periods else found) == len(rows):
                out.whole_tables.append(heading)
        elif days or (periods and wants_all):
            dated += [r for r in rows if _in(r, periods)]

    if not by_name and dated:
        about = _stems(question)  # "events": the table "Events AY 2026-27", not the holidays
        named = [r for r in dated if about & _stems(f"{r.table} {' '.join(r.columns)}")]
        by_name = named or dated
        chosen_tables = {(r.table, r.columns) for r in by_name}
        ids = {r.id for r in by_name}
        if wants_all:
            left_out = {r.id for key in chosen_tables for r in tables[key]} - ids
        out.fits = by_name
        out.names.append("the dates in the question")
    if periods:
        out.around = [r for r in out.fits if not _starts_in(r, periods)]
    out.wanted = {r.id for r in by_name}
    out.left_out = left_out - out.wanted
    out.is_list = wants_all and bool(out.fits) and not _narrower(question, out, title)
    if len(out.fits) == 1 and labels.issuperset(out.names):
        # D108: one row with the label "(Final)" is no list of "final" things: it is read, but
        # it takes no room from the rest and code does not add it to the answer
        out.is_list, out.left_out = False, set()
    return out


def _narrower(question: str, chosen: Chosen, title: str) -> bool:
    """The question names one more thing ("all conferences of ..."): a word that stands in some
    of the rows and not in the others. Then code can't say which rows are the answer."""
    used = " ".join(
        [title, *chosen.names, *(f"{r.table} {' '.join(r.columns)}" for r in chosen.fits)]
    )
    left = _stems(_MONTH.sub(" ", question)) - _stems(used)
    rows = [_stems(r.text) for r in chosen.fits if r.table not in chosen.whole_tables]
    return any(0 < sum(word in row for row in rows) < len(rows) for word in left)
