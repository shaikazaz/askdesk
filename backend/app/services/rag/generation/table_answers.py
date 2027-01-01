"""What Python adds to an answer, or answers alone (DECISIONS D103).

    with_missing_rows   a list the AI wrote is compared with the rows code chose; a row it
                    forgot is put in its place in the list
    row_list        the same rows, when there is no usable answer of the AI
    date_problems   "find wrong dates or weekdays": the calendar decides, no AI call
    duration        "how many days is it from ... to ...": Python counts

Every line shows the value as printed, with its source [S#]. What Python worked out is said to be
worked out: it never looks like something the document says.
"""

import re
from collections.abc import Sequence

from app.services.documents.date_audit import audit
from app.services.rag.context.context import Context, build_context
from app.services.rag.context.reading import Reading
from app.services.rag.context.row_filter import Record, days_asked, from_to, plain
from app.services.rag.context.rows import Row, rows_of
from app.services.rag.grounding.datecheck import find_dates
from app.services.rag.grounding.grounding import facts_of
from app.services.rag.retrieval.search import SearchHit

MOST_ADDED = 40  # more rows than this are counted, not listed
_MARKER = re.compile(r"\[S(\d+)\]")
_WRONG = r"(?:wrong|incorrect|invalid|impossible|error|mistake|typo|misprint)\w*"
_PRINTED = r"(?:dates|weekdays|days|totals|calendar|timetable|schedule)"
_ASKS_PROBLEMS = re.compile(
    r"\b(?:inconsisten|discrepan|mismatch|contradict)\w*.*\b(?:date|weekday|day|total)"
    r"|\b(?:date|weekday|day|total)\w*\b.*\b(?:inconsisten|discrepan|mismatch|contradict)"
    rf"|\b(?:find|list|identify|which|any|are|check|show|report)\b.*(?:\b{_WRONG}.*\b{_PRINTED}\b"
    rf"|\b{_PRINTED}\b.*\b{_WRONG})",
    re.I | re.S,
)
_ASKS_DURATION = re.compile(
    r"\bduration\b|\bhow long\b|\b(?:how many|number of|total|count(?: of)?)\s+(?:the\s+)?"
    r"(?:total\s+)?(?:calendar\s+)?days\b",
    re.I,
)
_OTHER_DAYS = re.compile(r"\b(?:working|teaching|class|instruction\w*|holi)\s?days?\b", re.I)
_A_DURATION = re.compile(r"\d\s+(?:calendar\s+|full\s+)?days?\b", re.I)


# --- lists ------------------------------------------------------------------------------------


def _source_of(record: Record, context: Context) -> int | None:
    return next((s.n for s in context.sources if record.text in s.content), None)


def _place(record: Record, lines: Sequence[str]) -> int | None:
    """The line of the answer that has the row: its name and its date in that line or the next
    two. A short name ("QAIC 2026") is enough beside all the dates of the row."""
    name = set(plain(record.name).split())
    said = facts_of(record.text).day_months
    for i, line in enumerate(lines):
        words = set(plain(line).split())
        shared = {w for w in name & words if len(w) >= 4 and not w.isdigit()}
        if shared and said and said <= facts_of(line).day_months:
            return i
        if len(name & words) < 0.7 * len(name):
            continue
        if not said or said & facts_of(" \n ".join(lines[i : i + 3])).day_months:
            return i
    return None


def _as_line(record: Record, n: int, late: bool = False) -> str:
    page = [f"page {record.page}"] if record.page else []
    note = " (started before this period)" if late else ""
    return f"- {' \u2013 '.join([*record.facts, *page])}{note} [S{n}]"


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _is_grouped(lines: Sequence[str], rows: Sequence[Record]) -> bool:
    """Does the answer put its rows under headings such as "**Department of Physics**"?"""
    cells = {plain(cell) for r in rows for cell in r.facts[1:]}
    return any(plain(_MARKER.sub(" ", line)) in cells for line in lines)


def _insert(lines: list[str], record: Record, new: str, rows: Sequence[Record]) -> None:
    """Puts a forgotten row where it belongs: below the row that stands before it in the
    document, or above the one that follows it."""
    at = rows.index(record)
    before = (_place(r, lines) for r in reversed(rows[:at]))
    after = (_place(r, lines) for r in rows[at + 1 :])
    if (i := next((x for x in before if x is not None), None)) is not None:
        indent, i = _indent(lines[i]), i + 1
        while i < len(lines) and lines[i].strip() and _indent(lines[i]) > indent:
            i += 1  # below the details of that row
    elif (i := next((x for x in after if x is not None), None)) is not None:
        indent = _indent(lines[i])
    else:
        indent, i = 0, len(lines)
    lines.insert(i, " " * indent + new)


def with_missing_rows(answer: str, reading: Reading) -> tuple[str, int, bool | None]:
    """(the answer with every chosen row in it, how many were added, is the list complete?).
    None: the question asks for no list that code can check."""
    chosen, context = reading.chosen, reading.context
    if not chosen.is_list:
        return answer, 0, None
    source = {r.id: _source_of(r, context) for r in chosen.fits}
    documents = {s.document_id for s in context.sources if s.n in source.values()}
    cited = {int(n) for n in _MARKER.findall(answer)}
    if answer and not documents & {s.document_id for s in context.sources if s.n in cited}:
        return answer, 0, None  # the answer comes from another document

    lines = answer.splitlines()
    missing = [r for r in chosen.fits if _place(r, lines) is None]
    unseen = sum(source[r.id] is None for r in missing)
    if unseen or len(missing) > MOST_ADDED:
        note = (
            f"This list is not complete: {len(missing)} of {len(chosen.fits)} rows of the document "
            "that fit are not shown. Open the source to see all of them."
        )
        return f"{answer}\n\n{note}".strip(), 0, False

    in_tables = [r for r in missing if r.table in chosen.whole_tables]
    late = [r for r in missing if r in chosen.around and r not in in_tables]
    single = [r for r in missing if r not in in_tables and r not in late]
    rows = [r for r in chosen.fits if r.table not in chosen.whole_tables and r not in late]
    at_the_end = [_as_line(r, source[r.id], late=True) for r in late]
    if _is_grouped(lines, chosen.fits):  # a line says its group itself
        at_the_end = [_as_line(r, source[r.id]) for r in single] + at_the_end
    else:
        for record in single:
            _insert(lines, record, _as_line(record, source[record.id]), rows)
    text = "\n".join(lines)
    blocks = ["\n".join(at_the_end)]
    for title in dict.fromkeys(r.table for r in in_tables):
        own = [r for r in in_tables if r.table == title]
        lead = f"**{title}** \u2013 this title holds for each of these entries:"
        blocks.append("\n".join([lead, *(_as_line(r, source[r.id]) for r in own)]))
    return "\n\n".join(b for b in (text, *blocks) if b), len(missing), True


def row_list(reading: Reading) -> str:
    """The chosen rows as an answer of its own; "" when they can't be shown completely."""
    text, added, complete = with_missing_rows("", reading)
    if not complete or not added:
        return ""
    return f"These entries of the document fit your question (chosen by code):\n{text}"


# --- wrong dates, weekdays and totals ---------------------------------------------------------


def _printed(row: Row) -> tuple[str, str]:
    """(its name, the rest of the row as printed)."""
    cells = [v for v in row.cells.values() if not re.fullmatch(r"\d+\s*[.)]?", v)]
    if not cells:
        return row.text[:120], ""
    if cells[0].lower().startswith("total"):
        printed = list(row.cells.values())[-1]
        return f"{cells[0]} ({row.under or row.hit.chunk.section or 'table'})", printed
    keep = [v for v in cells[1:] if re.search(r"\d[./-]\d|day\b", v)]
    return cells[0], ", ".join(from_to(v) for v in keep)


def date_problems(question: str, reading: Reading) -> tuple[str, Context] | None:
    """The answer to "which dates of the calendar are wrong?", with its sources, or None when
    the question is another one."""
    if not _ASKS_PROBLEMS.search(question) or not reading.pieces or not reading.best.sources:
        return None
    first = reading.best.sources[0]
    document = next((h.document for h in reading.hits if h.document.id == first.document_id), None)
    if document is None:
        return None
    hits = [SearchHit(p.chunk, document, 0.0, None, None, None) for p in reading.pieces]
    found, dates = audit(rows_of(hits))
    found = list({row.text: (row, why) for row, why in reversed(found)}.values())[::-1]
    asked = plain(question)
    named = [x for x in found if x[0].cells and plain(_printed(x[0])[0]) in asked]
    found = named or found
    if not dates:
        return None
    if not found:
        text = (
            f"I checked the {dates} dates printed in this document: every date exists, and the "
            "weekdays and totals fit [S1]."
        )
        return text, build_context(hits[:1])
    used = {row.hit.chunk.id for row, _ in found}
    context = build_context([h for h in hits if h.chunk.id in used], keep_all=True, budget=10**6)
    number = {s.chunk_id: s.n for s in context.sources}
    checked = (
        "I checked this entry with a calendar, and it does not fit."
        if named
        else f"I checked the {dates} dates printed in this document with a calendar. "
        f"{len(found)} {'entry does' if len(found) == 1 else 'entries do'} not fit."
    )
    lines = [f"{checked} Nothing is corrected here; ask the office which value is right."]
    for row, why in found:
        name, rest = _printed(row)
        page = f", page {row.hit.chunk.page}" if row.hit.chunk.page else ""
        lines.append(
            f"- **{name}**{page}. Printed: {rest or 'see the source'} "
            f"[S{number[row.hit.chunk.id]}]. Checked: {why}."
        )
    return "\n".join(lines), context


# --- days between two dates -------------------------------------------------------------------


def asks_duration(question: str) -> bool:
    return bool(_ASKS_DURATION.search(question)) and not _OTHER_DAYS.search(question)


def _counted(first, last, markers: str) -> str:
    days = (last - first).days
    return (
        f"Calculated by AskDesk from {first:%d.%m.%Y} and {last:%d.%m.%Y}: {days + 1} calendar "
        f"days, counting both dates ({days} from the first to the last) {markers}."
    )


def duration(question: str, reading: Reading) -> str:
    """The answer when the question names both days and a row of the document has them."""
    periods = days_asked(question) if asks_duration(question) else []
    if len(periods) != 1:
        return ""
    first, last = periods[0]
    asked = set(plain(question).split())

    def fit(record: Record) -> float:
        name = {w for w in plain(record.name).split() if len(w) > 2}
        return len(name & asked) / len(name) if name else 0

    def best(rows: list[Record]) -> Record | None:
        rows = [r for r in rows if fit(r) >= 0.5 and _source_of(r, reading.context)]
        return max(rows, key=fit, default=None)

    dated = [(r, r.period) for r in reading.records if r.period]
    both = best([r for r, own in dated if own == (first, last)])
    ends = [best([r for r, own in dated if own == (day, day)]) for day in (first, last)]
    rows = [both] if both else ends
    if None in rows:
        return ""
    lines = [_as_line(r, _source_of(r, reading.context)) for r in rows]
    markers = "".join(dict.fromkeys(f"[S{_source_of(r, reading.context)}]" for r in rows))
    return "\n".join(["In the document:", *lines, "", _counted(first, last, markers)])


def forgotten_duration(question: str, answer: str) -> str:
    """The AI gave the two dates and no number of days: the calculation to add."""
    if not asks_duration(question) or _A_DURATION.search(answer):
        return ""
    days = sorted({d.day for d in find_dates(answer)})
    if len(days) != 2:
        return ""
    return _counted(*days, "".join(dict.fromkeys(m[0] for m in _MARKER.finditer(answer))))
