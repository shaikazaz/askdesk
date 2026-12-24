"""What code checks in the work of the AI: every quote stands in its source, every number of a
claim stands in the quoted record, and all arithmetic is done here.

Nothing in this file reads the question or knows a topic. It compares the AI's output with the
text of the sources."""

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher

from app.services.ai_rag.schemas import Block, Calculation, FoundFact
from app.services.calculations import number_words, unknown_decimals, values_in
from app.services.claims import _apart
from app.services.context import Source
from app.services.datecheck import WEEKDAY_FULL, find_dates
from app.services.grounding import _SHORT_YEAR, _supported, day_months, numbers_in
from app.services.rows import cells_of

MIN_SAME_LINE = 0.85  # a quote with a small slip still points at its line, never at another one
MAX_TITLE = 160
_DASHES = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"})
_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def _plain(text: str) -> str:
    return " ".join(text.translate(_DASHES).translate(_QUOTES).lower().split()).strip(" .\"'")


@dataclass(frozen=True)
class Fact:
    """A fact whose quote was found. `record`: the whole lines of the source that hold it."""

    id: str
    subquestion: int
    statement: str
    source: int
    record: str
    title: str = ""  # the line above it: the title of its table or paragraph

    @property
    def proof(self) -> str:
        return f"{self.title}\n{self.record}" if self.title else self.record


@dataclass(frozen=True)
class Result:
    """A calculation done by code from quoted values."""

    id: str
    subquestion: int
    label: str
    text: str  # "4 + 20 + 20 = 44"
    value: Decimal | None
    sources: tuple[int, ...]

    @property
    def proof(self) -> str:
        return f"{self.label}: {self.text}"


def _lines_with(quote: str, content: str) -> tuple[int, int] | None:
    """(first, last) line of the content that hold the quote; None: it does not stand there."""
    lines = content.splitlines()
    wanted = _plain(quote)
    if len(wanted) < 3:
        return None
    plain = [_plain(x) for x in lines]
    for size in range(1, min(len(lines), 12) + 1):
        for at in range(len(lines) - size + 1):
            if wanted in " ".join(x for x in plain[at : at + size] if x):
                return at, at + size - 1
    # one word slipped ("Exams" for "Examinations"): the same line, and every number of it
    best = max(
        range(len(lines)),
        key=lambda i: SequenceMatcher(None, wanted, plain[i]).ratio(),
        default=None,
    )
    if best is None or SequenceMatcher(None, wanted, plain[best]).ratio() < MIN_SAME_LINE:
        return None
    return (best, best) if numbers_in(quote) <= numbers_in(lines[best]) else None


def _title_above(lines: Sequence[str], at: int) -> str:
    """The nearest line above that is no table row: "Odd Semester - AY 2031-32"."""
    if not cells_of(lines[at]):
        return ""
    for line in reversed(lines[:at]):
        if line.strip() and not cells_of(line):
            return line.strip() if len(line) <= MAX_TITLE else ""
    return ""


def _label(source: Source) -> str:
    """What a claim may say about the document itself: its title, date and section."""
    return f"{source.title}\n{source.doc_date or ''}\n{source.section or ''}"


def _supports(text: str, proof: str) -> bool:
    """Every number and every date of the text stands in the proof. A day counts only with its
    month: "3 December" is not proved by "03.11.2026", and in a grid the day must stand in the
    column of its month."""
    title = ""
    there, lines = day_months(proof), proof.splitlines()
    for day, month in day_months(text) - there:
        for line in lines:
            if _apart(line, day, month, title):
                break
            title = title if cells_of(line) else line
        else:
            return False
    allowed = numbers_in(proof) | number_words(proof)
    allowed |= {2000 + int(y) for y in _SHORT_YEAR.findall(proof)}  # "2026-27" and "2026-2027"
    short = {int(y) for y in _SHORT_YEAR.findall(text)}
    if not all(_supported(n, allowed, short) for n in numbers_in(text)):
        return False
    return not unknown_decimals(text, values_in(proof))


def proved_fact(found: FoundFact, new_id: str, sources: Mapping[int, Source]) -> Fact | None:
    """The fact with the record of its source, or None: the quote is not in the source, or the
    statement has a number that the record does not have."""
    source = sources.get(found.source)
    if source is None or not found.statement.strip():
        return None
    place = _lines_with(found.quote, source.content)
    if place is None:
        return None
    lines = source.content.splitlines()
    record = "\n".join(lines[place[0] : place[1] + 1])
    title = _title_above(lines, place[0])
    if not _supports(found.statement, f"{_label(source)}\n{title}\n{record}"):
        return None
    return Fact(new_id, found.subquestion, found.statement.strip(), found.source, record, title)


# --- arithmetic --------------------------------------------------------------------------------


def _number(text: str) -> Decimal | None:
    m = re.search(r"-?\d+(?:,\d+)*(?:\.\d+)?", text)
    try:
        return Decimal(m[0].replace(",", "")) if m else None
    except InvalidOperation:
        return None


def _shown(value: Decimal) -> str:
    value = value.quantize(Decimal("0.01")) if value != value.to_integral_value() else value
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _date(text: str) -> dt.date | None:
    found = find_dates(text)
    return found[0].day if len(found) == 1 else None


def _in_record(value: str, proof: str) -> bool:
    if day := _date(value):
        return day in {f.day for f in find_dates(proof)}
    number = _number(value)
    known = {_number(x) for x in re.findall(r"-?\d+(?:,\d+)*(?:\.\d+)?", proof)}
    return number is not None and (number in known or abs(number) in known)


def _dates_result(operation: str, days: Sequence[dt.date]) -> tuple[str, Decimal | None] | None:
    if operation == "weekday":
        texts = [f"{d:%d.%m.%Y} is a {WEEKDAY_FULL[d.weekday()]}" for d in days]
        return ", ".join(texts), None
    if len(days) != 2 or days[1] < days[0]:
        return None
    both = operation == "days_inclusive"
    n = (days[1] - days[0]).days + both
    how = "counting both dates" if both else "from the first date to the second"
    return f"{days[0]:%d.%m.%Y} to {days[1]:%d.%m.%Y} = {n} days, {how}", Decimal(n)


def _numbers_result(operation: str, v: Sequence[Decimal]) -> tuple[str, Decimal] | None:
    shown = [_shown(x) for x in v]
    listed = ", ".join(shown)
    if operation == "sum":
        return f"{' + '.join(shown)} = {_shown(sum(v))}", sum(v, Decimal(0))
    if operation == "average":
        mean = sum(v, Decimal(0)) / len(v)
        return f"({' + '.join(shown)}) / {len(v)} = {_shown(mean)}", mean
    if operation in ("minimum", "maximum"):
        best = min(v) if operation == "minimum" else max(v)
        return f"{operation} of {listed} = {_shown(best)}", best
    if operation == "product":
        out = Decimal(1)
        for x in v:
            out *= x
        return f"{' x '.join(shown)} = {_shown(out)}", out
    if len(v) != 2:
        return None
    a, b = v
    if operation == "difference":
        a, b = max(a, b), min(a, b)
        return f"{_shown(a)} - {_shown(b)} = {_shown(a - b)}", a - b
    if b == 0:
        return None
    if operation == "ratio":
        return f"{_shown(a)} / {_shown(b)} = {_shown(a / b)}", a / b
    if operation == "percentage":
        share = a / b * 100
        return f"{_shown(a)} of {_shown(b)} = {_shown(share)}%", share
    return None


def calculate(
    asked: Calculation, new_id: str, facts: Mapping[str, Fact], results: Mapping[str, Result]
) -> Result | None:
    """The AI says what to calculate from which quoted values; code calculates. None: a value
    does not stand in its record, or the operation does not fit the values."""
    values: list[str] = []
    numbers: list[Decimal] = []
    used: list[int] = []
    for item in asked.inputs:
        if (earlier := results.get(item.fact)) is not None:
            if earlier.value is None:
                return None
            values.append("")
            numbers.append(earlier.value)
            used += earlier.sources
            continue
        fact = facts.get(item.fact)
        if fact is None:
            return None
        if asked.operation != "count" and not _in_record(item.value, fact.proof):
            return None
        values.append(item.value)
        numbers.append(_number(item.value) or Decimal(0))
        used.append(fact.source)
    if not values:
        return None
    if asked.operation == "count":
        done = f"{len(values)} counted", Decimal(len(values))
    elif asked.operation in ("weekday", "days_between", "days_inclusive"):
        days = [_date(v) for v in values]
        done = None if None in days else _dates_result(asked.operation, days)
    else:
        done = _numbers_result(asked.operation, numbers)
    if done is None:
        return None
    text, value = done
    return Result(
        new_id, asked.subquestion, asked.label.strip(), text, value, tuple(dict.fromkeys(used))
    )


# --- the claims of the answer ------------------------------------------------------------------


def block_problem(
    block: Block,
    facts: Mapping[str, Fact],
    results: Mapping[str, Result],
    sources: Mapping[int, Source],
) -> str | None:
    """Why this block can't be shown: no evidence, or a number that its evidence lacks."""
    known = [i for i in block.evidence if i in facts or i in results]
    if not known:
        return "no_evidence"
    proof = "\n".join(
        [facts[i].proof for i in known if i in facts]
        + [results[i].proof for i in known if i in results]
        + [_label(sources[facts[i].source]) for i in known if i in facts]
        + [_label(sources[n]) for i in known if i in results for n in results[i].sources]
    )
    return None if _supports(block.text, proof) else "number_not_in_evidence"


def markers(block: Block, facts: Mapping[str, Fact], results: Mapping[str, Result]) -> str:
    numbers = [facts[i].source for i in block.evidence if i in facts]
    numbers += [n for i in block.evidence if i in results for n in results[i].sources]
    return "".join(f"[S{n}]" for n in dict.fromkeys(numbers))
