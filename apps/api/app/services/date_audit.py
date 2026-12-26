"""Which dates of a document look wrong? (DECISIONS D86, extends D14)

The document is never corrected: the date is shown as printed, with the reason why it looks
wrong. Only facts a calendar or the table itself proves, no guessing and no AI:

- a day that does not exist: 31.09.2027;
- a weekday that does not fit: "03.03.2025, Wednesday" was a Monday;
- an end before its start: "31.12.2026 01.01.2026";
- a year or month that does not fit a table that is otherwise in date order."""

import calendar
import datetime as dt
import re
from collections.abc import Sequence
from itertools import pairwise

from app.services.datecheck import WEEKDAY_FULL, find_dates
from app.services.rows import Row

_CHECK = re.compile(
    r"\b(?:inconsisten\w*|invalid|incorrect|wrong\w*|mistakes?|errors?(?!\s+(?:codes?|messages?|numbers?))|misprint\w*|typos?|"
    r"impossible|mismatch\w*|printing|suspicious|anomal\w*|contradict\w*)\b",
    re.I,
)
_ABOUT_DATES = re.compile(r"\b(?:dates?|days?|weekdays?|calendar|deadlines?)\b", re.I)
_ASKS = re.compile(
    r"\b(?:identify|find|list|show|check|are there|is there|any|which|what|spot|detect|point|"
    r"flag|mark|highlight|warn)\b",
    re.I,
)
# "What happens if I enter a wrong date of birth?" is about the reader's own mistake
_OWN = re.compile(
    r"\b(?:if (?:i|we|a|the|my|someone)(?! (?:date|day|weekday))|my|"
    r"i (?:have|entered|gave|made|filled)|enter(?:ed)?|form)\b",
    re.I,
)
OWN_MISTAKE = _OWN
_NUMERIC = re.compile(r"(?<![\d.\-/])(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?!\d)")
_WEEKDAYS = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b", re.I)
_FAR = 60  # days a date may stand away from its neighbours in a sorted table
_ORDERED = 0.85


def asks_for_check(question: str) -> bool:
    return bool(
        _CHECK.search(question)
        and _ABOUT_DATES.search(question)
        and _ASKS.search(question)
        and not _OWN.search(question)
    )


def mentions_check(text: str) -> bool:
    return bool(_CHECK.search(text))


def _impossible(text: str) -> list[str]:
    out = []
    for m in _NUMERIC.finditer(text):
        day, month, year = map(int, m.groups())
        if not 1900 <= year <= 2100 or (
            1 <= month <= 12 and day <= calendar.monthrange(year, month)[1]
        ):
            continue
        if 1 <= month <= 12 and day <= 31:
            name, last = calendar.month_name[month], calendar.monthrange(year, month)[1]
            out.append(f"{m[0]} is printed, but {name} has only {last} days")
        elif day <= 12 and month <= 31:
            continue  # month first: 08/25/2026
        else:
            out.append(f"{m[0]} is printed, and there is no such day")
    return out


def _weekdays(text: str) -> list[str]:
    """Pairs dates and weekdays in their order when a row has as many of one as of the other."""
    dates = [(m[0], m.groups()) for m in _NUMERIC.finditer(text)]
    names = [m[0].capitalize() for m in _WEEKDAYS.finditer(text)]
    if not dates or len(dates) != len(names):
        return []
    out = []
    for (shown, (day, month, year)), name in zip(dates, names, strict=True):
        try:
            real = WEEKDAY_FULL[dt.date(int(year), int(month), int(day)).weekday()]
        except ValueError:
            continue
        if real != name:
            out.append(f"{shown} is printed as {name}, but it is a {real}")
    return out


def _first_day(row: Row) -> dt.date | None:
    found = find_dates(row.text)
    return found[0].day if found else None


def _out_of_place(rows: Sequence[Row]) -> dict[int, tuple[str, bool]]:
    """{row: (reason, enough alone)} in tables that are in date order. A row that only stands
    in another place ("Winter Break" at the end of the list) is not wrong for that; one whose
    year does not fit is."""
    out: dict[int, tuple[str, bool]] = {}
    tables: dict[tuple, list[tuple[int, dt.date]]] = {}
    for i, row in enumerate(rows):
        day = _first_day(row) if row.cells else None
        if day:
            tables.setdefault(row.table, []).append((i, day))
    for found in tables.values():
        # D89: rows that fit exactly with another year are misprints, not a table out of order
        year = {
            k
            for k in range(1, len(found) - 1)
            if _only_the_year(found[k][1], found[k - 1][1], found[k + 1][1])
        }
        pairs = list(pairwise(x for k, x in enumerate(found) if k not in year))
        breaks = sum(a[1] > b[1] for a, b in pairs)
        # one misprint is one break, also in a table of seven rows
        if len(found) < 6 or breaks > max(1, (1 - _ORDERED) * len(pairs)):
            continue
        for k, (i, day) in enumerate(found):
            if k in year:
                before, after = found[k - 1][1], found[k + 1][1]
                shown = find_dates(rows[i].text)[0].text
                around = (
                    f"are in {before.year}"
                    if before.year == after.year
                    else f"go from {before:%d.%m.%Y} to {after:%d.%m.%Y}"
                )
                out[i] = f"{shown} is printed, but the rows around it {around}{_of(rows[i])}", True
                continue
            near = [d for _, d in found[max(0, k - 2) : k] + found[k + 1 : k + 3]]
            low, high = min(near), max(near)
            if (high - low).days > _FAR or low <= day <= high:
                continue
            away = min(abs((day - low).days), abs((day - high).days))
            if away <= _FAR:
                continue
            shown = find_dates(rows[i].text)[0].text
            wrong_year = low.year == high.year and day.year != low.year
            wrong_year = wrong_year and _fits(day, low, high)
            if wrong_year:
                why = f"{shown} is printed, but the rows around it are in {low.year}{_of(rows[i])}"
            else:
                why = (
                    f"{shown} stands between dates from {low.day} {low:%B %Y} to "
                    f"{high.day} {high:%B %Y}"
                )
            out[i] = why, wrong_year
    return out


def _only_the_year(day: dt.date, before: dt.date, after: dt.date) -> bool:
    """ "29.04.2031" between 19.04.2032 and 04.05.2032: with their year it fits exactly. The
    same over New Year (D89): "04.01.2031" between 30.12.2031 and 25.01.2032."""
    if before > after or before <= day <= after:
        return False
    for year in {before.year, after.year} - {day.year}:
        try:
            if before <= day.replace(year=year) <= after:
                return True
        except ValueError:
            continue
    return False


_ACADEMIC_YEAR = re.compile(r"\b(?:AY\s*)?20\d{2}\s*[-\u2010-\u2015/]\s*(?:20)?\d{2}\b", re.I)


def _of(row: Row) -> str:
    """The academic year the table names itself: the reader sees why the year is suspicious."""
    named = _ACADEMIC_YEAR.search(f"{row.under} | {row.hit.chunk.section or ''}")
    return f", in a table for {named[0]}" if named else ""


def _fits(day: dt.date, low: dt.date, high: dt.date) -> bool:
    try:
        moved = day.replace(year=low.year)
    except ValueError:
        return False
    return (low - moved).days <= _FAR and (moved - high).days <= _FAR


def audit(rows: Sequence[Row]) -> tuple[list[tuple[Row, str]], int]:
    """([(row, what looks wrong)], how many dates were read)."""
    placed = _out_of_place(rows)
    out, read = [], 0
    for i, row in enumerate(rows):
        read += len(_NUMERIC.findall(row.text)) or len(find_dates(row.text))
        reasons = _impossible(row.text) + _weekdays(row.text)
        days = [d.day for d in find_dates(row.text)]
        if row.cells and len(days) == 2 and days[1] < days[0]:
            a, b = (d.text for d in find_dates(row.text))
            reasons.insert(0, f"it is printed as {a} to {b}: it ends before it starts")
        if i in placed and (reasons or placed[i][1]):
            reasons.append(placed[i][0])
        if reasons:
            out.append((row, "; ".join(reasons)))
    return out, read
