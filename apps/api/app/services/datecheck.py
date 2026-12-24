"""Date check (DECISIONS D14): a weekday printed in a source that doesn't match the calendar.

The List of Holidays 2027 prints "DEEPAVALI 29-09-2027 FRIDAY", but 29-09-2027 is a
Wednesday (the real Diwali 2027 is Friday 29-10-2027). AskDesk must repeat the document,
never change it, but it can say that something looks wrong:

    Note: the document lists this date as Friday, but 29-09-2027 is a Wednesday.
    Please confirm with the office.

How it works (no LLM, no guessing):
- `find_dates` finds full dates (with a year) in the usual formats: 29-09-2027, 29.09.2027,
  29/09/27, 2027-09-29, 29 September 2027, 29th Sep, 2027, September 29, 2027.
- `printed_weekdays` pairs a weekday name with a date in a source only when they sit next
  to each other on one line with nothing but separators between them ("29-09-2027 |
  FRIDAY", "02 December 2026 (Wednesday)", "Date: 14.01.2027, Day: Thursday",
  "Friday, April 17, 2026"). A weekday that touches two dates is ambiguous and ignored, so
  "Friday, April 17, 2026 Saturday, April 18, 2026" gives no pairing for Saturday.
- `date_warnings(answer, sources)` returns one note per date in the answer that a cited
  source prints with the wrong weekday. Dates without a year, misread OCR text
  ("29-O9-2027", "FRlDAY") and correct pairs give nothing.
- `with_right_weekdays(answer, sources)` corrects a weekday the AI made up (D86).
"""

import datetime as dt
import re
from dataclasses import dataclass
from itertools import pairwise

_WEEKDAY_NAMES = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}  # fmt: skip
WEEKDAY_FULL = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_WEEKDAY = re.compile(
    r"(?<![A-Za-z])(" + "|".join(sorted(_WEEKDAY_NAMES, key=len, reverse=True)) + r")(?![A-Za-z])",
    re.IGNORECASE,
)
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_ORD = r"(?:st|nd|rd|th)?"
_DATE_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?<![\d])(\d{4})-(\d{1,2})-(\d{1,2})(?![\d])"), "ymd"),
    (re.compile(r"(?<![\d.\-/])(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?![\d])"), "dmy"),
    (
        re.compile(rf"(?<![\d])(\d{{1,2}}){_ORD}\s+(?:of\s+)?{_MONTH},?\s+(\d{{4}})(?![\d])", re.I),
        "d_month_y",
    ),
    (
        re.compile(rf"(?<![A-Za-z]){_MONTH}\s+(\d{{1,2}}){_ORD},?\s+(\d{{4}})(?![\d])", re.I),
        "month_d_y",
    ),
]
# Only these may stand between a date and its weekday: spaces, | , ; : ( ) hyphens, dashes
# and the word "Day".
_SEP = r"[\s|,;:()\-\u2013\u2014]*"
_GAP = re.compile(rf"^{_SEP}(?:day\s*:?)?{_SEP}$", re.IGNORECASE)
_MAX_GAP = 12


@dataclass(frozen=True)
class FoundDate:
    day: dt.date
    start: int
    end: int
    text: str


def _year(raw: str) -> int:
    year = int(raw)
    return 2000 + year if year < 100 else year


def _make(kind: str, groups: tuple[str, ...]) -> dt.date | None:
    try:
        if kind == "ymd":
            return dt.date(int(groups[0]), int(groups[1]), int(groups[2]))
        if kind == "dmy":
            return dt.date(_year(groups[2]), int(groups[1]), int(groups[0]))
        if kind == "d_month_y":
            return dt.date(int(groups[2]), _MONTHS[groups[1][:3].lower()], int(groups[0]))
        return dt.date(int(groups[2]), _MONTHS[groups[0][:3].lower()], int(groups[1]))
    except (ValueError, KeyError):
        return None  # 31-02-2027, a misread number: not a date


def find_dates(text: str) -> list[FoundDate]:
    found: list[FoundDate] = []
    for pattern, kind in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            if any(f.start < match.end() and match.start() < f.end for f in found):
                continue  # already part of another date
            day = _make(kind, match.groups())
            if day is not None and 1900 <= day.year <= 2100:
                found.append(FoundDate(day, match.start(), match.end(), match.group()))
    return sorted(found, key=lambda f: f.start)


def _touches(text: str, a_end: int, b_start: int) -> bool:
    if b_start < a_end or b_start - a_end > _MAX_GAP:
        return False
    return _GAP.match(text[a_end:b_start]) is not None


def _touch(line: str, a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return _touches(line, a_end, b_start) or _touches(line, b_end, a_start)


_JOINED = re.compile(r"[\s(),]*(?:to|till|until|and|&|-|\u2013|\u2014)[\s(),]*", re.I)


def _listed(line: str, a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    """Two dates, or two weekdays, side by side or joined: "Monday to Saturday"."""
    if _touch(line, a_start, a_end, b_start, b_end):
        return True
    between = line[a_end:b_start] if a_end <= b_start else line[b_end:a_start]
    return _JOINED.fullmatch(between) is not None


def _pairs(line: str) -> list[tuple[FoundDate, re.Match[str]]]:
    """Each date with the weekday that belongs to it and to no other date.

    A pair must stand alone: a weekday that touches two dates, a weekday next to another
    weekday ("Tuesday Thursday") or a date next to another date ("18.12.2025 19.12.2025")
    is part of a list whose columns may have been merged (OCR tables), so it is skipped.
    D86: so is a range; in "30.11.2026 to 12.12.2026, Monday to Saturday" the Monday stands
    beside 12.12.2026 and belongs to 30.11.2026."""
    dates, weekdays = find_dates(line), list(_WEEKDAY.finditer(line))
    pairs = []
    for match in weekdays:
        near = [d for d in dates if _touch(line, match.start(), match.end(), d.start, d.end)]
        if len(near) != 1:
            continue
        day = near[0]
        in_weekday_list = any(
            other is not match
            and _listed(line, match.start(), match.end(), other.start(), other.end())
            for other in weekdays
        )
        in_date_list = any(
            other is not day and _listed(line, day.start, day.end, other.start, other.end)
            for other in dates
        )
        if not in_weekday_list and not in_date_list:
            pairs.append((day, match))
    return pairs


def printed_weekdays(text: str) -> list[tuple[dt.date, int]]:
    """(date, weekday the text prints for it) for each unambiguous pair, line by line."""
    return [
        (day.day, _WEEKDAY_NAMES[match.group(1).lower()])
        for line in text.splitlines()
        for day, match in _pairs(line)
    ]


def date_warnings(answer: str, sources: list[str]) -> list[str]:
    """One note per date in the answer that a source prints with the wrong weekday.

    No note when another cited source mentions the same date WITHOUT the wrong weekday: a
    corrigendum ("DEEPAVALI printed as 29-09-2027, read as 29-10-2027") has already dealt
    with it, and the answer can say so itself."""
    wrong: dict[dt.date, int] = {}
    settled: set[dt.date] = set()
    for text in sources:
        bad = {day: weekday for day, weekday in printed_weekdays(text) if day.weekday() != weekday}
        for day, weekday in bad.items():
            wrong.setdefault(day, weekday)
        settled |= {f.day for f in find_dates(text)} - set(bad)
    notes: list[str] = []
    seen: set[dt.date] = set()
    for found in find_dates(answer):
        if found.day in wrong and found.day not in settled and found.day not in seen:
            seen.add(found.day)
            printed = WEEKDAY_FULL[wrong[found.day]]
            real = WEEKDAY_FULL[found.day.weekday()]
            notes.append(
                f"Note: the document lists this date as {printed}, but {found.text} is a "
                f"{real}. Please confirm with the office."
            )
    return notes


def _weekdays_by_place(text: str) -> set[tuple[dt.date, int]]:
    """Also from "Date: 21.04.2027 30.04.2027, Day: Wednesday Friday": first to first."""
    pairs = set(printed_weekdays(text))
    for line in text.splitlines():
        days = [f.day for f in find_dates(line)]
        names = [_WEEKDAY_NAMES[m[1].lower()] for m in _WEEKDAY.finditer(line)]
        if len(days) == len(names):
            pairs |= set(zip(days, names, strict=True))
    return pairs


def _right_in_ranges(line: str, known: set[dt.date], printed: set[tuple[dt.date, int]]) -> str:
    """D87: the weekdays of a range, and of a date without its year: "29 October (Monday) to
    6 November 2026 (Sunday)", "29.10.2026 to 06.11.2026, Monday to Saturday". First weekday to
    first date, when as many of each stand together. "3 August to 30 November, Monday to
    Friday" may be a timetable: weekdays after a range are touched only when a source prints
    the weekdays of these dates."""
    from app.services.durations import dates_in  # it imports this module

    marks = [(a, b, day) for a, b, day in dates_in(line, known)]
    marks += [(m.start(), m.end(), m) for m in _WEEKDAY.finditer(line)]
    groups: list[list[tuple]] = []
    end = 0
    for mark in sorted(marks, key=lambda m: (m[0], m[1])):
        near = groups and (
            mark[0] <= end
            or _GAP.match(line[end : mark[0]])
            or _JOINED.fullmatch(line[end : mark[0]])
        )
        if near:
            groups[-1].append(mark)
        else:
            groups.append([mark])
        end = max(end, mark[1]) if near else mark[1]
    # "6 November 2026" gives "29 October" beside it its year; "30 April" alone has none
    written = {f.day for f in find_dates(line)}
    sure = written | {d for d in known if d.year in {w.year for w in written}}
    changes = []
    for group in groups:
        days = [m for m in group if isinstance(m[2], dt.date)]
        names = [m for m in group if not isinstance(m[2], dt.date)]
        if not days or len(days) != len(names):
            continue
        kinds = [isinstance(m[2], dt.date) for m in group]
        in_turn = all(a != b for a, b in pairwise(kinds))
        if len(days) > 1 and not in_turn:
            sourced = all((d[2], d[2].weekday()) in printed for d in days)
            if not kinds[0] or not sourced:
                continue
        for (_, _, day), (start, stop, match) in zip(days, names, strict=True):
            said = _WEEKDAY_NAMES[match[1].lower()]
            if day in sure and said != day.weekday() and (day, said) not in printed:
                changes.append((start, stop, WEEKDAY_FULL[day.weekday()]))
    for start, stop, name in sorted(changes, reverse=True):
        line = line[:start] + name + line[stop:]
    return line


def with_right_weekdays(answer: str, sources: list[str]) -> str:
    """D86: "21 April 2027 (Friday)" where no source says so: the AI wrote a wrong weekday, and
    the calendar knows the right one. A wrong weekday that a source prints stays as printed;
    date_warnings tells the reader about it."""
    printed = {pair for text in sources for pair in _weekdays_by_place(text)}
    lines = answer.split("\n")
    known = {f.day for text in sources for f in find_dates(text)}
    for i, line in enumerate(lines):
        line = _right_in_ranges(line, known, printed)
        for found, name in reversed(_pairs(line)):
            day, said = found.day, _WEEKDAY_NAMES[name[1].lower()]
            if said != day.weekday() and (day, said) not in printed:
                line = line[: name.start()] + WEEKDAY_FULL[day.weekday()] + line[name.end() :]
        lines[i] = line
    return "\n".join(lines)
