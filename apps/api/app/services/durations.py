"""Day counts worked out by code (SPEC E2; DECISIONS D80).

"Exams run from 4 to 19 January 2027 (16 days)" is right, but no source prints "16", so the
grounding check deleted the sentence and the student saw "not found" (the owner's failed
questions, 22 Dec 2026). Counting days needs no model, so code does it, twice:

- `duration_notes` (before the answer): the question asks for a number of days -> the date
  ranges in the sources with their exact length go into the prompt's notes.
- `checked_day_counts` (after it): a number written as a day count ("16 days", "Days: 16") is
  accepted when it is the exact length of the date range written next to it and both dates
  are in the cited sources. "17 days" for that range is still unsupported.

Both days are counted. When a source says "No examinations will be held on Sundays or on 14,
15 and 16 January", the count without those days is known too ("11 exam days").
"""

import datetime as dt
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.services.datecheck import _MONTHS, find_dates

_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?(?![a-z])"
)
_ORD = r"(?:st|nd|rd|th)?"
_DASH = r"[-\u2010-\u2015\u2212]"
_JOIN = rf"\s*(?:{_DASH}|to|until|till|and|&)\s*"
_YEAR = r"(?:,?\s*((?:19|20)\d{2}))?(?!\d)"
# "4-19 January 2027", "4 to 19 Jan", "4 January"
_DAYS_MONTH = re.compile(
    rf"(?<![\d./-])(\d{{1,2}}){_ORD}(?:{_JOIN}(\d{{1,2}}){_ORD})?\s*(?:of\s+)?{_MONTH}{_YEAR}", re.I
)
# "January 4-19, 2027", "Jan 4"
_MONTH_DAYS = re.compile(
    rf"(?<![a-z]){_MONTH}\s*(\d{{1,2}}){_ORD}(?![\d.:])(?:{_JOIN}(\d{{1,2}}){_ORD}(?![\d.:]))?{_YEAR}",
    re.I,
)
# "16 days", "16 calendar days", "16-day", "16 (calendar) days"
_COUNT_DAYS = re.compile(
    rf"(?<![\d.,/-])(\d{{1,3}})(?:\s|{_DASH})*(?:\(?[a-z]+\)?(?:\s|{_DASH})+){{0,3}}?days?\b", re.I
)
# "Days: 16", "total days = 16", "duration: 16"
_DAYS_COUNT = re.compile(
    r"\b(?:days?|duration)\)?\**\s*(?:[:=]|is|are)\s*\**(\d{1,3})(?![\d.,/-]*\d)", re.I
)
_CLAUSE_END = re.compile(r"[;\n]|\bwhile\b|\bwhereas\b|\bbut\b", re.I)
_NO_DAYS = re.compile(
    r"\bno\s+(?:examinations?|exams?|class(?:es)?)\b[^\n]{0,160}(?:\n[^\n]{0,60})?", re.I
)
_DAY_LIST = re.compile(
    rf"((?:\d{{1,2}}{_ORD}(?:\s*(?:,|and|&)\s*)*)+)\s*{_MONTH}(?:,?\s*((?:19|20)\d{{2}}))?", re.I
)
_NARROWER = re.compile(r"\b(?:exam\w*|working|teaching|exclud\w*|without|except|sundays?)\b", re.I)
_ASKS_DAYS = re.compile(
    r"\b(?:how\s+(?:many|long)|total|tot?l|number|no\.?|count|calculate|duration|length|kitne)\b",
    re.I,
)
_DAY_WORD = re.compile(r"\b(?:days?|duration|long|din|weeks?)\b", re.I)
# a row about the exams themselves, not about registering or paying for them
_EXAM_ROW = re.compile(r"\b(?:exam\w*|regular|arrears?|semesters?)\b", re.I)
_OTHER_WINDOW = re.compile(
    r"\b(?:regist\w*|fees?|feedback|apply\w*|application|grad\w+|classes|break)\b", re.I
)
_ISSUED = re.compile(r"\b(?:dated|issued(?:\s+on)?|dt\.?)$", re.I)
MAX_NOTES = 14


@dataclass(frozen=True)
class DateRange:
    start: dt.date
    end: dt.date
    at: int  # position of its first date in the text
    until: int  # position after its last date


def inclusive_days(start: dt.date, end: dt.date) -> int:
    return (end - start).days + 1


def _year_of(raw: str | None) -> int | None:
    return int(raw) if raw else None


def _date(year: int, month: int, day: int) -> dt.date | None:
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def dates_in(text: str, known: Iterable[dt.date] = ()) -> list[tuple[int, int, dt.date]]:
    """(start, end, date) for every date in the text, in order. A date without a year ("4 to
    19 January") takes the year of a known date (the sources') with the same day and month."""
    found: list[tuple[int, int, int, int, int | None]] = []
    taken: list[tuple[int, int]] = []
    for f in find_dates(text):
        # "4-19 January 2027": find_dates sees only the 19th; the range pattern below has both
        found.append((f.start, f.end, f.day.day, f.day.month, f.day.year))
    for pattern, month_at, days_at in ((_DAYS_MONTH, 3, (1, 2)), (_MONTH_DAYS, 1, (2, 3))):
        for m in pattern.finditer(text):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append(m.span())
            month, year = _MONTHS[m.group(month_at)[:3].lower()], _year_of(m.group(4))
            for i in days_at:
                if m.group(i) and 1 <= int(m.group(i)) <= 31:
                    found.append((m.start(i), m.end(), int(m.group(i)), month, year))
    years = {(d.month, d.day): d.year for d in sorted(known)}
    out: dict[tuple[dt.date, int], tuple[int, int, dt.date]] = {}
    last_year = None
    for start, end, day, month, year in sorted(found, key=lambda x: (x[0], x[4] is None)):
        year = year or years.get((month, day)) or last_year
        if year is None:
            continue
        last_year = year
        value = _date(year, month, day)
        if value and not any(d == value and abs(s - start) < 20 for d, s in out):
            out[(value, start)] = (start, end, value)
    return sorted(out.values())


def _names_a_document(line: str, start: int, end: int) -> bool:
    before, after = line[:start].rstrip(), line[end:].lstrip()
    return bool(_ISSUED.search(before)) or (before.endswith("(") and after.startswith(")"))


def ranges_in(text: str, known: Iterable[dt.date] = ()) -> list[DateRange]:
    """Pairs of dates that follow each other on one line, the first not after the second. A
    document's own date ("Circular 15 (11 Dec 2026): 15 March to ...") starts no range."""
    out: list[DateRange] = []
    offset = 0
    for line in text.split("\n"):
        dates = [d for d in dates_in(line, known) if not _names_a_document(line, d[0], d[1])]
        i = 0
        while i + 1 < len(dates):
            (s1, _, a), (_, e2, b) = dates[i], dates[i + 1]
            if a < b:
                out.append(DateRange(a, b, offset + s1, offset + e2))
                i += 2
            else:
                i += 1
        offset += len(line) + 1
    return out


def days_without(start: dt.date, end: dt.date, source_text: str) -> int | None:
    """The days left when the source names days with no exams or classes in the range."""
    skipped: set[dt.date] = set()
    every = [start + dt.timedelta(n) for n in range(inclusive_days(start, end))]
    for rule in _NO_DAYS.finditer(source_text):
        if re.search(r"\bsundays?\b", rule.group(0), re.I):
            skipped |= {d for d in every if d.weekday() == 6}
        for days in _DAY_LIST.finditer(rule.group(0)):
            month = _MONTHS[days.group(2)[:3].lower()]
            wanted = {int(n) for n in re.findall(r"\d{1,2}", days.group(1))}
            skipped |= {d for d in every if d.month == month and d.day in wanted}
    return len(every) - len(skipped) if skipped else None


def _day_counts(unit: str) -> list[tuple[int, int, int]]:
    """(number, start, end) of every day count written in the unit."""
    found = {(m.start(1), m.end()): int(m.group(1)) for m in _COUNT_DAYS.finditer(unit)}
    found |= {(m.start(1), m.end()): int(m.group(1)) for m in _DAYS_COUNT.finditer(unit)}
    return [(n, s, e) for (s, e), n in sorted(found.items())]


def _range_for(ranges: Sequence[DateRange], unit: str, start: int, end: int) -> DateRange | None:
    """The range a day count talks about: the one that opens right after it ("16 days (4 to
    19 January)"), else the last one before it in the same clause, else the next one there."""
    after = next((r for r in ranges if r.at >= end), None)
    if after and after.at - end <= 14 and not _CLAUSE_END.search(unit[end : after.at]):
        return after
    before = next((r for r in reversed(ranges) if r.until <= start), None)
    if before and not _CLAUSE_END.search(unit[before.until : start]):
        return before
    if after and not _CLAUSE_END.search(unit[end : after.at]):
        return after
    return None


def checked_day_counts(
    unit: str, source_texts: Sequence[str], rule_texts: Sequence[str] | None = None
) -> set[int]:
    """Numbers in the unit that are a right day count: the exact length of the range next to
    them, both dates taken from the cited sources. rule_texts: every part of the cited
    documents we have ("No examinations on Sundays" can stand in the next chunk)."""
    counts = _day_counts(unit)
    if not counts:
        return set()
    known = {d for text in source_texts for _, _, d in dates_in(text)}
    ranges = [r for r in ranges_in(unit, known) if r.start in known and r.end in known]
    good: set[int] = set()
    bad: set[int] = set()
    joined = "\n".join(source_texts if rule_texts is None else rule_texts)
    for number, start, end in counts:
        found = _range_for(ranges, unit, start, end)
        if found is None:
            continue
        right = {inclusive_days(found.start, found.end)}
        if _NARROWER.search(unit):
            fewer = days_without(found.start, found.end, joined)
            right |= {fewer} if fewer else set()
        (good if number in right else bad).add(number)
    return good - bad


def wrong_day_counts(
    unit: str, source_texts: Sequence[str], rule_texts: Sequence[str] | None = None
) -> set[int]:
    """Day counts that contradict the range next to them, even when the number happens to be
    printed somewhere in the source ("16 days" next to 20-23 January)."""
    known = {d for text in source_texts for _, _, d in dates_in(text)}
    ranges = [r for r in ranges_in(unit, known) if r.start in known and r.end in known]
    good = checked_day_counts(unit, source_texts, rule_texts)
    printed = {n for text in source_texts for n, _, _ in _day_counts(text)}
    wrong = {
        n
        for n, s, e in _day_counts(unit)
        if _range_for(ranges, unit, s, e) is not None and n not in good
    }
    return wrong - printed


_PLAIN_DAYS = re.compile(r"\b(\d{1,3})(\s+(?:calendar\s+|total\s+)?days\b)", re.I)


def with_right_day_counts(text: str, source_texts: Sequence[str]) -> str:
    """D86: "24.05.2027 to 05.06.2027: 16 calendar days" -> 13. The dates are right and the sum
    is not: correct the sum, because the line check would drop the whole line with its dates.
    Only on a line with one range, and never for "exam days" or "working days"."""
    known = {d for source in source_texts for _, _, d in dates_in(source)}
    lines = []
    for line in text.split("\n"):
        ranges = [r for r in ranges_in(line, known) if r.start in known and r.end in known]
        counts = _PLAIN_DAYS.findall(line)
        if len(ranges) == 1 and len(counts) == 1:
            wrong = wrong_day_counts(line, source_texts)
            right = (ranges[0].end - ranges[0].start).days + 1
            if int(counts[0][0]) in wrong:
                line = _PLAIN_DAYS.sub(lambda m, n=right: f"{n}{m[2]}", line)
        lines.append(line)
    return "\n".join(lines)


def asks_for_days(question: str) -> bool:
    return bool(_ASKS_DAYS.search(question) and _DAY_WORD.search(question))


def _words(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]{4,}", text.lower())}


def duration_notes(
    question: str, sources: Sequence[tuple[int, str]], documents: Sequence[object] = ()
) -> list[str]:
    """documents: the document of each source (its parts share their "no exams on" rule).
    Notes for the answer prompt: [S1] 04.01.2027 to 19.01.2027: write "16 calendar days"."""
    if not asks_for_days(question):
        return []
    asked = _words(question)
    rated: list[tuple[int, int, str]] = []
    seen: set[tuple[dt.date, dt.date]] = set()
    keys = list(documents) or [n for n, _ in sources]
    whole = {
        key: "\n".join(t for (_, t), k in zip(sources, keys, strict=True) if k == key)
        for key in keys
    }
    for (n, text), key in zip(sources, keys, strict=True):
        for line in text.split("\n"):
            for r in ranges_in(line):
                if (r.start, r.end) in seen:
                    continue
                seen.add((r.start, r.end))
                days, how = f"{inclusive_days(r.start, r.end)} calendar days", "write"
                fewer = days_without(r.start, r.end, whole[key])
                if fewer and _EXAM_ROW.search(line) and not _OTHER_WINDOW.search(line):
                    # one phrase to copy, so the student sees both counts
                    how = "write both counts"
                    days += f" ({fewer} exam days, without the dates the document excludes)"
                note = f'[S{n}] {r.start:%d.%m.%Y} to {r.end:%d.%m.%Y}: {how} "{days}"'
                rated.append((-len(asked & _words(line)), len(rated), note))
    return [note for _, _, note in sorted(rated)[:MAX_NOTES]]


def with_calendar_days(answer: str, source_texts: Sequence[str]) -> str:
    """ "04.01.2027 to 19.01.2027, 11 exam days" -> "..., 16 calendar days, 11 exam days".
    For a checked answer that gives only the days left without Sundays and holidays: the
    owner counts both days, so the student sees both numbers. Lines that already hold the
    whole count, or whose dates are not in the sources, stay as they are."""
    known = {d for text in source_texts for _, _, d in dates_in(text)}
    lines = answer.split("\n")
    for i, line in enumerate(lines):
        ranges = [r for r in ranges_in(line, known) if r.start in known and r.end in known]
        counts = _day_counts(line)
        for number, start, end in reversed(counts):
            found = _range_for(ranges, line, start, end)
            whole = inclusive_days(found.start, found.end) if found else 0
            fewer_days = number < whole and re.search(r"\bexam", line[start:end], re.I)
            if fewer_days and whole not in {n for n, _, _ in counts}:
                line = f"{line[:start]}{whole} calendar days, {line[start:]}"
        lines[i] = line
    return "\n".join(lines)
