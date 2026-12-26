"""The days a question limits itself to (DECISIONS D96).

"All events of this department from 3 August to 30 November 2026" was answered with the whole
year, and the answer called itself complete: `months_asked` reads whole months only and gave up
at the first day number, and nobody noticed the limit that was lost. Here the limit is read as a
window with a first and a last day. An event of several days counts when at least one of its days
is inside. A date that is still in the question after this was not understood
(`dates_left`): then code never says "these are all of them"."""

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.services.datecheck import _MONTHS, find_dates
from app.services.rows import last_day

_NAMES = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
_DASH = r"[-\u2010-\u2015\u2212]"
_ORD = r"(?:st|nd|rd|th)?"


def _date(name: str) -> str:
    """A date as people write it; its parts are named <name>1d, <name>1m, <name>1y and so on."""
    return (
        rf"(?:(?P<{name}1d>\d{{1,2}}){_ORD}\s*(?:of\s+)?(?P<{name}1m>{_NAMES})"
        rf"(?:[\s,'-]*(?P<{name}1y>20\d\d)\b)?"
        rf"|(?P<{name}2m>{_NAMES})\s*(?P<{name}2d>\d{{1,2}}){_ORD}(?!\d)"
        rf"(?:\s*,?\s*(?P<{name}2y>20\d\d)\b)?"
        rf"|(?P<{name}3d>\d{{1,2}})[./-](?P<{name}3m>\d{{1,2}})[./-](?P<{name}3y>20\d\d)\b"
        rf"|(?P<{name}4y>20\d\d)-(?P<{name}4m>\d\d)-(?P<{name}4d>\d\d)\b"
        rf"|(?P<{name}5m>{_NAMES})\s+(?P<{name}5y>20\d\d)\b)"
    )


_DATE = re.compile(rf"(?<![\w./-]){_date('a')}", re.I)
_RANGE = re.compile(
    rf"(?P<lead>\b(?:from|between|during|within)\s+)?(?<![\w./-])"
    rf"(?:{_date('a')}|(?P<only>\d{{1,2}}){_ORD})"
    rf"\s*(?P<join>{_DASH}|\b(?:to|until|till|through|up\s?to|and|&)\b)\s*(?:the\s+)?{_date('b')}",
    re.I,
)
_BEFORE = re.compile(rf"\b(?P<word>before|until|till|up\s?to|by)\s+(?:the\s+)?{_date('a')}", re.I)
_AFTER = re.compile(rf"\b(?P<word>after|since|from)\s+(?:the\s+)?{_date('a')}", re.I)


@dataclass(frozen=True)
class Window:
    start: dt.date
    end: dt.date
    phrase: str  # as it stands in the question

    def has(self, days: Sequence[dt.date]) -> bool:
        """At least one day of the event is inside."""
        return bool(days) and days[0] <= self.end and last_day(days) >= self.start

    def cuts(self, days: Sequence[dt.date]) -> bool:
        """It counts, and some of its days are outside."""
        return self.has(days) and (days[0] < self.start or last_day(days) > self.end)

    @property
    def text(self) -> str:
        if self.start == dt.date.min:
            return f"up to {self.end:%d.%m.%Y}"
        if self.end == dt.date.max:
            return f"from {self.start:%d.%m.%Y} on"
        if self.start == self.end:
            return f"on {self.start:%d.%m.%Y}"
        return f"from {self.start:%d.%m.%Y} to {self.end:%d.%m.%Y}"


def _parts(m: re.Match, name: str) -> tuple[int | None, int, int | None] | None:
    """(day, month, year); day None: a whole month. None: this side has no month."""
    groups = m.groupdict()
    for i in "12345":
        month = groups.get(f"{name}{i}m")
        if month:
            number = int(month) if month.isdigit() else _MONTHS[month[:3].lower()]
            day, year = groups.get(f"{name}{i}d"), groups.get(f"{name}{i}y")
            return int(day) if day else None, number, int(year) if year else None
    return None


def _year(month: int, years: set[int] | None) -> int | None:
    """Of the one academic year (July to June) the question is about."""
    if not years or len(years) != 1:
        return None
    (first,) = years
    return first if month >= 7 else first + 1


def _day(day: int | None, month: int, year: int | None, *, last: bool) -> dt.date | None:
    if year is None:
        return None
    try:
        if day is not None:
            return dt.date(year, month, day)
        after = dt.date(year + month // 12, month % 12 + 1, 1)
        return after - dt.timedelta(days=1) if last else dt.date(year, month, 1)
    except ValueError:
        return None  # 31 November


def window_in(question: str, years: set[int] | None) -> Window | None:
    """The one range of days the question names; None without one, or when it has two."""
    found = []
    for m in _RANGE.finditer(question):
        joined_by_and = m["join"].lower() in ("and", "&")
        if joined_by_and and (m["lead"] or "").strip().lower() != "between":
            continue  # "on 3 August and 30 November": two days
        b = _parts(m, "b")
        a = (int(m["only"]), b[1], b[2]) if m["only"] else _parts(m, "a")
        if a and b and a[0] is None and b[0] is None:
            return None  # whole months: services/evidence.py, months_asked
        if not a or not b:
            continue
        year_b = b[2] or (a[2] + (b[1] < a[1]) if a[2] else _year(b[1], years))
        year_a = a[2] or (year_b - (a[1] > b[1]) if year_b else None)
        start, end = _day(a[0], a[1], year_a, last=False), _day(b[0], b[1], year_b, last=True)
        if not start or not end or start > end:
            return None  # an unknown year, 31 November, or backwards: nothing is guessed
        found.append(Window(start, end, m[0]))
    if found:
        return found[0] if len(found) == 1 else None
    for pattern in (_BEFORE, _AFTER):
        for m in pattern.finditer(question):
            parts = _parts(m, "a")
            if not parts:
                continue
            day, month, year = parts
            word = m["word"].lower().replace(" ", "")
            is_last = word in ("until", "till", "upto", "by", "after")
            edge = _day(day, month, year or _year(month, years), last=is_last)
            if edge is None:
                continue
            step = dt.timedelta(days=1)
            if pattern is _BEFORE:
                found.append(Window(dt.date.min, edge - step if word == "before" else edge, m[0]))
            else:
                found.append(Window(edge + step if word == "after" else edge, dt.date.max, m[0]))
    if len(found) == 2 and found[0].start == dt.date.min and found[1].end == dt.date.max:
        before, after = found  # "after 1 September and before 10 October"
        if after.start <= before.end:
            return Window(after.start, before.end, "")
    return found[0] if len(found) == 1 else None


def days_named(question: str, years: set[int] | None) -> list[Window]:
    """The single days: "on 3 September 2026", "on 3 September and 2 November"."""
    out = []
    for m in _DATE.finditer(question):
        day, month, year = _parts(m, "a")
        if day is not None and (d := _day(day, month, year or _year(month, years), last=False)):
            out.append(Window(d, d, m[0]))
    return out


_MONTH = re.compile(rf"(?<![\w./-])(?P<m>{_NAMES})(?:\s*,?\s*(?P<y>20\d\d)\b)?", re.I)


def month_window(question: str, years: set[int] | None) -> Window | None:
    """The one whole month the question names ("in October 2026"), as its days (D98)."""
    found = [m for m in _MONTH.finditer(question) if m["y"] or m["m"].lower() != "may"]
    if len(found) != 1:
        return None
    (m,) = found
    month = _MONTHS[m["m"][:3].lower()]
    year = int(m["y"]) if m["y"] else _year(month, years)
    first, last = _day(None, month, year, last=False), _day(None, month, year, last=True)
    return Window(first, last, m[0]) if first and last else None


def without_window(question: str, windows: Sequence[Window]) -> str:
    for w in windows:
        question = (
            question.replace(w.phrase, " ")
            if w.phrase
            else _AFTER.sub(" ", _BEFORE.sub(" ", question))
        )
    return question


def dates_left(question: str) -> bool:
    """Is a day still named that nobody read?"""
    return bool(find_dates(question)) or any(
        _parts(m, "a")[0] is not None for m in _DATE.finditer(question)
    )
