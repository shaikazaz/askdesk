"""Relative dates (SPEC D10): "is tomorrow a holiday?" asked on 2 Nov 2026 is about Tuesday,
3 November 2026. Resolved before search with today's date in Asia/Kolkata.

resolve_dates() returns:
- text:     the question with the date written after the phrase:
            "is tomorrow (Tuesday 3 November 2026) a holiday?" (an extra search query)
- days:     the exact days the question is about (at most 7: a week), for a date search
            that finds "03.11.2026", "3rd November", "November 3" and "03-11-2026" in chunks
- notes:    lines for the answer prompt: 'tomorrow = Tuesday, 3 November 2026'
Open ranges ("next holiday", "upcoming") get a note ("after ...") but no exact days.
Hinglish "aaj" = today. "kal" (tomorrow OR yesterday) is ambiguous and left alone.
"""

import datetime as dt
import re
from dataclasses import dataclass, field

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WD = "|".join(WEEKDAYS)
_MONTHS = "january february march april may june july august september october november december"
MONTHS = tuple(_MONTHS.split())


def long_date(day: dt.date) -> str:
    return f"{day.strftime('%A')} {day.day} {day.strftime('%B')} {day.year}"


@dataclass(frozen=True)
class DateHints:
    text: str
    days: list[dt.date] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return bool(self.notes)


def _week(start: dt.date) -> list[dt.date]:
    return [start + dt.timedelta(days=i) for i in range(7)]


def _monday(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


def _next_weekday(today: dt.date, weekday: int, *, skip_this_week: bool) -> dt.date:
    """The coming `weekday` (not today). "next Monday" on a Sunday is tomorrow; said earlier
    in the week it also means the coming one (the common Indian English use)."""
    ahead = (weekday - today.weekday()) % 7 or 7
    day = today + dt.timedelta(days=ahead)
    if skip_this_week and day - today < dt.timedelta(days=1):  # never today
        day += dt.timedelta(days=7)
    return day


# (pattern, kind). Longer phrases first so "day after tomorrow" wins over "tomorrow".
_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bday after tomorrow\b", re.I), "day_after"),
    (re.compile(r"\b(?:tomorrow|tmrw|tmr|tommorow|tomorow)\b", re.I), "tomorrow"),
    (re.compile(r"\b(?:today|tonight|aaj)\b", re.I), "today"),
    (re.compile(r"\byesterday\b", re.I), "yesterday"),
    (re.compile(r"\bnext week\b", re.I), "next_week"),
    (re.compile(r"\b(?:this|current) week\b", re.I), "this_week"),
    (re.compile(r"\blast week\b", re.I), "last_week"),
    (re.compile(rf"\b(?:next|coming|this) ({_WD})\b", re.I), "weekday"),
    (re.compile(r"\bnext month\b", re.I), "next_month"),
    (re.compile(r"\b(?:this|current) month\b", re.I), "this_month"),
    (re.compile(r"\b(?:next|upcoming|coming)\b", re.I), "upcoming"),
]


def resolve_dates(question: str, today: dt.date) -> DateHints:
    text = question
    days: list[dt.date] = []
    notes: list[str] = []
    taken: list[tuple[int, int]] = []

    inserts: list[tuple[int, str]] = []

    def annotate(match: re.Match, label: str) -> None:
        # positions refer to the original question; inserted from the end at the finish
        taken.append((match.start(), match.end()))
        inserts.append((match.end(), f" ({label})"))

    for pattern, kind in _RULES:
        for match in pattern.finditer(question):
            if any(a <= match.start() < b for a, b in taken):
                continue
            phrase = match.group(0)
            if kind in ("today", "tomorrow", "yesterday", "day_after"):
                offset = {"today": 0, "tomorrow": 1, "yesterday": -1, "day_after": 2}[kind]
                day = today + dt.timedelta(days=offset)
                days.append(day)
                notes.append(f'"{phrase}" = {long_date(day)}')
                annotate(match, long_date(day))
            elif kind in ("this_week", "next_week", "last_week"):
                start = _monday(today) + dt.timedelta(
                    weeks={"this_week": 0, "next_week": 1, "last_week": -1}[kind]
                )
                week = _week(start)
                days.extend(week)
                span = f"{long_date(week[0])} to {long_date(week[-1])}"
                notes.append(f'"{phrase}" = {span}')
                annotate(match, span)
            elif kind == "weekday":
                weekday = WEEKDAYS.index(match.group(1).lower())
                day = _next_weekday(today, weekday, skip_this_week=True)
                days.append(day)
                notes.append(f'"{phrase}" = {long_date(day)}')
                annotate(match, long_date(day))
            elif kind in ("this_month", "next_month"):
                first = today.replace(day=1)
                if kind == "next_month":
                    first = (first + dt.timedelta(days=32)).replace(day=1)
                label = f"{first.strftime('%B')} {first.year}"
                notes.append(f'"{phrase}" = {label}')
                annotate(match, label)
            elif kind == "upcoming":
                notes.append(f'"{phrase}" = after today, {long_date(today)}')
                annotate(match, f"after {long_date(today)}")
    for position, insert in sorted(inserts, reverse=True):
        text = text[:position] + insert + text[position:]
    return DateHints(text=text, days=sorted(set(days)), notes=notes)


def day_pattern(day: dt.date) -> str:
    """A Postgres regex (case-insensitive, ~*) for the ways documents write this day:
    03.11.2026, 3-11-2026, 03/11/26, 3rd November (2026), 03 Nov, November 3."""
    d, m = day.day, day.month
    month = MONTHS[m - 1]
    dd = rf"0?{d}"
    mm = rf"0?{m}"
    yy = rf"(?:{day.year}|{day.year % 100:02d})"
    names = rf"(?:{month}|{month[:3]})"
    return (
        rf"\y{dd}[./-]{mm}[./-]{yy}\y"
        rf"|\y{dd}(?:st|nd|rd|th)?\s*(?:of\s+)?{names}\y"
        rf"|\y{names}\.?\s+{dd}(?:st|nd|rd|th)?\y"
    )


def days_pattern(days: list[dt.date]) -> str | None:
    if not days:
        return None
    return "|".join(f"(?:{day_pattern(d)})" for d in days)
