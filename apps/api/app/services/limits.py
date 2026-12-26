"""Values compared with a printed range or limit, by code (DECISIONS D99).

A small AI reads the numbers of a report and compares them wrongly: "90.0 is outside the range
70.0 - 100.0", "70% is more than 75%". Which of two numbers is larger is no matter of
judgement.

- `by_range`: "which values are outside the reference range?", "is the glucose normal?": rows
  with a column for the value and one for its range ("13.0 - 17.0");
- `percent_row`: "is 10% allowed for an event of kind B?" beside a table of kinds and limits;
- `right_comparison`: a wrong "more than" or "less than" between two numbers of an answer.

No document, test or product is named here."""

import re
from collections.abc import Sequence

from app.services.context import Source
from app.services.plan import Fact, Plan, words_of
from app.services.rows import SERIAL, Row

_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_RANGE = re.compile(rf"^\W*({_NUMBER})\s*(?:-|\u2013|\u2014|to)\s*({_NUMBER})\b")
_UP_TO = re.compile(rf"^\W*(?:<|\u2264|up\s+to|below|less\s+than|max\w*)\s*({_NUMBER})", re.I)
_FROM = re.compile(rf"^\W*(?:>|\u2265|at\s+least|above|more\s+than|min\w*)\s*({_NUMBER})", re.I)
_RANGE_COLUMN = re.compile(
    r"\b(?:range|reference|normal|limits?|allowed|permitted|spec\w*)\b", re.I
)
_VALUE_COLUMN = re.compile(r"\b(?:results?|values?|measured|observed|reading|actual|found)\b", re.I)
_UNIT_COLUMN = re.compile(r"\bunits?\b", re.I)
_OUT = re.compile(
    r"\b(?:outside|out\s+of|abnormal|not\s+(?:normal|within|in)|beyond|unusual|exceed\w*)\b", re.I
)
_HIGH = re.compile(r"\b(?:too\s+high|above|over|higher|exceed\w*)\b", re.I)
_LOW = re.compile(r"\b(?:too\s+low|below|under|lower)\b", re.I)
_IN = re.compile(r"\b(?:normal|within|inside|in\s+range|in\s+the)\b", re.I)
_ASKS = words_of(
    "which what values value results result tests test outside out range ranges reference normal "
    "abnormal within inside high low higher lower above below beyond limit limits not report lab "
    "laboratory too under over exceed exceeds unusual reading readings measured allowed permitted "
    "patient mine all any are there"
)
MIN_ROWS = 2


def _value(text: str) -> float | None:
    m = re.match(rf"^\W*({_NUMBER})", text)
    return float(m[1].replace(",", "")) if m else None


def _bounds(text: str) -> tuple[float, float] | None:
    if m := _RANGE.match(text):
        return float(m[1].replace(",", "")), float(m[2].replace(",", ""))
    if m := _UP_TO.match(text):
        return float("-inf"), float(m[1].replace(",", ""))
    if m := _FROM.match(text):
        return float(m[1].replace(",", "")), float("inf")
    return None


def _judged(row: Row) -> tuple[int, str] | None:
    """(-1 below, 0 inside, 1 above; the line to show)"""
    value = limit = unit = None
    for key, cell in row.cells.items():
        if _RANGE_COLUMN.search(key) and (bounds := _bounds(cell)):
            limit = (*bounds, cell)
        elif _VALUE_COLUMN.search(key) and _value(cell) is not None:
            value = (_value(cell), cell)
        elif _UNIT_COLUMN.search(key):
            unit = cell
    if value is None or limit is None or limit[0] > limit[1]:
        return None
    side = -1 if value[0] < limit[0] else 1 if value[0] > limit[1] else 0
    where = {-1: "below", 0: "within", 1: "above"}[side]
    shown = f"{value[1]} {unit}" if unit and unit not in value[1] else value[1]
    return side, f"{_name(row)}: {shown}, {where} the printed range {limit[2]}"


def _name(row: Row) -> str:
    """The first cell with words that is no value: "Glucose, fasting"."""
    return next(
        (v for v in row.cells.values() if not SERIAL.match(v) and re.search(r"[A-Za-z]{2}", v)), ""
    )


def by_range(question: str, rows: Sequence[Row], years: set[int] | None = None) -> Plan | None:
    out, inside = bool(_OUT.search(question)), bool(_IN.search(question))
    high, low = bool(_HIGH.search(question)), bool(_LOW.search(question))
    if not (out or inside or high or low):
        return None
    judged = [(r, j) for r in {r.text: r for r in rows}.values() if r.cells and (j := _judged(r))]
    if not judged:
        return None
    asked = words_of(question)
    named = [(r, j) for r, j in judged if (n := words_of(_name(r))) and n <= asked]
    if named:
        return Plan("limits", [Fact("", j[1], (r,), True) for r, j in named])
    title = words_of(judged[0][0].hit.document.title or "")
    if asked - _ASKS - title or len(judged) < MIN_ROWS:
        return None
    if high != low and not out:
        fits = [x for x in judged if x[1][0] == (1 if high else -1)]
        what = f"{'above' if high else 'below'} the printed range"
    elif out:
        fits, what = [x for x in judged if x[1][0]], "outside the printed range"
    else:
        fits, what = [x for x in judged if not x[1][0]], "within the printed range"
    lead = f"{len(fits)} of {len(judged)} values are {what}:"
    if not fits:
        fits, lead = judged, f"None of the {len(judged)} values is {what}:"
    return Plan("limits", [Fact("", j[1], (r,), True) for r, j in fits], lead=lead)


_PERCENT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*%")
_YES_OR_NO = re.compile(r"^\W*(?:yes|no)\b", re.I)
MIN_SHARED = 2
_ANYONE = words_of("student students member members person people candidate candidates")


def percent_row(text: str, question: str, sources: Sequence[Source]) -> str:
    """The reply says Yes or No to a percentage, and a table gives each kind its own limit: the
    row of the asked kind, with the comparison. "": no table, or two rows fit equally well."""
    asked = {float(x) for x in _PERCENT.findall(question)}
    if len(asked) != 1 or not _YES_OR_NO.match(text):
        return ""
    words, (value,) = words_of(question), asked
    for source in sources:
        rows = [
            (words & words_of(line) - _ANYONE, float(found[0]), line.strip())
            for line in source.content.splitlines()
            if "|" in line and len(found := _PERCENT.findall(line)) == 1
        ]
        if len(rows) < MIN_ROWS:
            continue
        # only words that no other row has tell the rows apart: "course" stands in all of them
        own = [
            len(shared - frozenset().union(*(o[0] for j, o in enumerate(rows) if j != i)))
            for i, (shared, _, _) in enumerate(rows)
        ]
        best = max(own)
        if best < MIN_SHARED or own.count(best) > 1:
            continue
        _, limit, line = rows[own.index(best)]
        than = "exactly" if value == limit else "less than" if value < limit else "more than"
        shown = re.sub(r"\s*\|\s*", ": ", line).rstrip(" .:")
        return f"{shown} [S{source.n}]. {value:g}% is {than} {limit:g}% [S{source.n}]."
    return ""


_COMPARISON = re.compile(
    rf"(?P<a>{_NUMBER})(?P<unit_a>\s*(?:%|[a-z]+)?)\s+(?P<is>is|are)\s+"
    rf"(?P<word>more|greater|higher|less|lower|fewer)\s+than\s+(?:the\s+)?"
    rf"(?:(?:minimum|maximum|required|limit)\s+(?:of\s+)?)?(?P<b>{_NUMBER})(?P<unit_b>\s*(?:%|[a-z]+)?)",
    re.I,
)
_MORE = ("more", "greater", "higher")


def right_comparison(text: str) -> str:
    """ "70% is more than 75%" -> "70% is less than 75%", only between two of one unit."""

    def fixed(m: re.Match) -> str:
        a, b = (float(m[k].replace(",", "")) for k in ("a", "b"))
        if ("%" in m["unit_a"]) != ("%" in m["unit_b"]) or a == b:
            return m[0]
        if (a > b) == (m["word"].lower() in _MORE):
            return m[0]
        at = m.start("word") - m.start()
        return f"{m[0][:at]}{'more' if a > b else 'less'}{m[0][at + len(m['word']) :]}"

    return _COMPARISON.sub(fixed, text)
