"""Does a value stand for what the sentence says it stands for? (DECISIONS D91)

The number check asks "does this number stand in the cited source?". On 24 Dec 2026 that let
these through, each with a citation: a date with another year, a total of the other semester,
"February: 19 days" (19 is August), "the CLA marks deadline for the practical examinations"
(two rows in one), and "the figures match" (no value at all, so nothing was checked).

Everything here compares the sentence with the table rows of its own sources. No row, no
objection: text that is no table is left to the other checks."""

import re
from collections.abc import Sequence
from types import SimpleNamespace

from app.services.datecheck import find_dates
from app.services.rows import SERIAL, WEEKDAY, Row, plain, rows_of, semester_of
from app.services.search import SearchHit

_MARKER = re.compile(r"\[S\d+\]")
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.]*\w)")
# "AY 2026-27", "CLA-3", "S. No.: 16", "2.": a name or a place, not a value
_NO_VALUE = re.compile(
    r"\b(?:AY|academic year)\s*\d{4}(?:\s*[-\u2010-\u2015/]\s*\d{2,4})?"
    r"|\b[A-Za-z]{2,}[-\u2010-\u2015]\d+\b"
    r"|\b(?:s\.?\s*no\.?|no\.|row|page|p\.)\s*:?\s*\d+|^\s*\d{1,2}[.)]\s",
    re.I | re.M,
)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)(?:[a-z]*)\b(?:[-\s]*(?:20)?(\d{2})\b)?",
    re.I,
)
TEXT_WORDS = 6  # a line with so many words that is no row is a sentence


def table_rows(sources: Sequence, sentences: bool = False) -> list[Row]:
    """sentences: also the lines with a date that are no table row (they have no cells)."""
    out = []
    for s in sources:
        if getattr(s, "kind", "") == "catalog":
            continue
        document = SimpleNamespace(id=s.document_id, title=s.title, doc_date=None)
        chunk = SimpleNamespace(id=s.chunk_id, content=s.content, page=s.page, section=s.section)
        found = rows_of([SearchHit(chunk, document, 0.0, None, None, None)])
        out += [r for r in found if r.cells or sentences]
    return out


def _about_a_sentence(unit: str, sources: Sequence) -> bool:
    """Is there a sentence (no table row) in the sources that the unit may be about?"""
    from app.services.plan import words_of

    rows = {r.text for r in table_rows(sources)}
    said = words_of(_MARKER.sub(" ", unit))
    return any(
        len(said & words_of(x)) >= max(2, len(said) / 3)
        for s in sources
        for x in map(str.strip, s.content.splitlines())
        if x not in rows and len(plain(x).split()) >= TEXT_WORDS
    )


def wrong_years(line: str, sources: Sequence) -> set[int]:
    """ "29 April 2026" when the sources print that day only with 2027. A line that also gives
    the printed date ("you wrote 2026, the calendar prints 29.04.2027") is right."""
    printed: dict[tuple[int, int], set[int]] = {}
    for s in sources:
        for f in find_dates(f"{s.content}\n{getattr(s, 'label', '')}"):
            printed.setdefault((f.day.day, f.day.month), set()).add(f.day.year)
    said: dict[tuple[int, int], set[int]] = {}
    for f in find_dates(line):
        if _YEAR.search(f.text):
            said.setdefault((f.day.day, f.day.month), set()).add(f.day.year)
    return {
        min(years) for day, years in said.items() if day in printed and not years & printed[day]
    }


def _values(row: Row) -> set[str]:
    return {n.lstrip("0") or "0" for n in re.findall(r"\d+(?:\.\d+)?", row.text)}


def _numbers(line: str) -> set[str]:
    """The values of a line, without its dates, names and years."""
    text = _NO_VALUE.sub(" ", _MARKER.sub(" ", line))
    for f in reversed(find_dates(text)):
        text = f"{text[: f.start]} {text[f.end :]}"
    text = _MONTH.sub(" ", _YEAR.sub(" ", text))
    return {n.lstrip("0") or "0" for n in _NUMBER.findall(text)}


def other_semester(line: str, above: str, rows: Sequence[Row]) -> set[int]:
    """Values the line gives for one semester that stand only in rows of the other one."""
    semester = semester_of(line) or (semester_of(above) if not _both(line) else None)
    if not semester or not rows:
        return set()
    out: set[int] = set()
    dates = find_dates(line)
    for f in dates:
        having = [r for r in rows if f.day in r.days]
        if having and all(r.semester not in (semester, None) for r in having):
            out.add(f.day.day)
    # beside dates a number is often a day count that code has checked already
    for n in _numbers(line) if len(_numbers(line)) == 1 and not dates else ():
        having = [r for r in rows if n in _values(r)]
        if having and all(r.semester not in (semester, None) for r in having):
            out.add(int(float(n)))
    return out


def _both(line: str) -> bool:
    return bool(re.search(r"\bodd\b", line, re.I) and re.search(r"\beven\b", line, re.I))


def wrong_month(line: str, above: str, rows: Sequence[Row]) -> set[int]:
    """ "February-27: 19 days" when the total row prints 20 under February."""
    from app.services.plan import total_row, words_of  # it imports this module's users

    bare = _MARKER.sub(" ", line)
    months, numbers = list(_MONTH.finditer(bare)), _numbers(bare)
    if len(months) != 1 or len(numbers) != 1 or find_dates(bare):
        return set()
    month, (number,) = months[0], numbers
    words = words_of(_MONTH.sub(" ", bare)) - {"month"}
    semester = semester_of(line) or semester_of(above)
    right = []
    for t in filter(None, map(total_row, rows)):
        if semester and t.row.semester not in (semester, None):
            continue
        if words and not words & words_of(t.name):
            continue  # "2 holidays in February": this table does not count holidays
        right += [
            v
            for k, v in t.parts
            if k.lower()[:3] == month[1].lower()
            and (not month[2] or k.rstrip()[-2:] == month[2] or not k.rstrip()[-2:].isdigit())
        ]
    return {int(float(number))} if right and all(v != float(number) for v in right) else set()


def _core(name: str) -> frozenset[str]:
    """The words that make this row the one it is: "practical exam", not "window", "last date"."""
    from app.services.plan import words_of

    return words_of(name) - {"start", "end"}


def two_rows_in_one(line: str, rows: Sequence[Row]) -> set[int]:
    """The date of one row beside the whole name of another one."""
    from app.services.plan import words_of

    said, days = words_of(_MARKER.sub(" ", line)), {f.day for f in find_dates(line)}
    if len(days) != 1 or not rows:
        return set()
    (day,) = days
    owners = [r for r in rows if day in r.days]
    if not owners or any(_core(r.name) and _core(r.name) <= said for r in owners):
        return set()
    known = frozenset().union(*(_core(r.name) for r in owners))
    for r in rows:
        core = _core(r.name)
        if r.days and day not in r.days and len(core) >= 2 and core <= said and core - known:
            return {day.day}
    return set()


def says_nothing_checkable(unit: str, sources: Sequence) -> bool:
    """A verdict about a table without one value of it ("the figures match", "the earliest one
    is in the even semester", "difference: 0"). Nobody can check it against the source, so it
    is not shown. It is fine as soon as it names a value, a date or a row."""
    if not table_rows(sources) or _about_a_sentence(unit, sources):
        return False
    text = _MARKER.sub(" ", unit)
    if find_dates(text) or _numbers(text) - {"0"} or _MONTH.search(text):
        return False
    if re.search(WEEKDAY, text, re.I):
        return False
    said = f" {plain(text)} "
    for row in table_rows(sources):
        cells = {plain(v) for v in row.cells.values() if not SERIAL.match(v)}
        columns = {plain(k) for k in row.cells}
        if any(c and c not in columns and f" {c} " in said for c in cells):
            return False
    return True


def record_problems(
    unit: str, sources: Sequence, above: str = "", *, verdicts: bool = True, meaning: bool = True
) -> set[int]:
    """The numbers of the unit that stand for something else; {0}: a verdict without a value
    (verdicts). meaning=False: only what a table proves; an AI has judged the words (D90)."""
    rows, dated = table_rows(sources), table_rows(sources, sentences=True)
    out: set[int] = set()
    title = above
    for line in filter(str.strip, unit.splitlines()):
        out |= wrong_years(line, sources) | other_semester(line, title, dated)
        out |= wrong_month(line, title, rows)
        if meaning:
            out |= two_rows_in_one(line, rows)
        if semester_of(line) and not find_dates(line) and not _numbers(line):
            title = line
    if verdicts and not out and says_nothing_checkable(unit, sources):
        out.add(0)
    return out
