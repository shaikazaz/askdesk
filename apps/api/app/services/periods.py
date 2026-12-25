"""From when to when is "the odd semester"? (DECISIONS D95)

"All events of this department during the odd semester" listed the whole academic year: the word
"odd" stood in the question, no code used it, and the answer still called itself complete. A
table of events has no semester column, so the semester is a period with two dates, and both
are looked up in the calendar itself: classes start, and teaching ends. The answer prints them,
so a student sees which days were counted. "The whole semester with the exams" ends with the
end-term exams instead. Without these two rows nothing is filtered in silence: the question
goes to the AI."""

import datetime as dt
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.services.rows import Row

_WIDE = re.compile(
    r"\b(?:includ\w+|with)\s+(?:the\s+)?(?:\w+[\s-]+){0,2}exam\w*"
    r"|\b(?:whole|entire|full|complete)\s+(?:odd|even)?\s*(?:academic\s+)?sem\w*"
    r"|\bacademic period\b",
    re.I,
)
# "the odd-semester teaching period": which days count, as the semester itself (D96)
_TEACHING = re.compile(r"\b(?:teaching|class(?:es)?)\s+(?:period|time|days?|weeks?)\b", re.I)


@dataclass(frozen=True)
class Period:
    semester: str
    first: Row  # the row its first day comes from
    last: Row

    @property
    def start(self) -> dt.date:
        return self.first.days[0]

    @property
    def end(self) -> dt.date:
        return self.last.days[-1]

    def has(self, row: Row) -> bool:
        """An event of several days counts when one of its days is inside."""
        return bool(row.days) and row.days[0] <= self.end and row.days[-1] >= self.start

    def text(self) -> str:
        return (
            f"{self.semester} semester, {self.start:%d.%m.%Y} ({self.first.name}) to "
            f"{self.end:%d.%m.%Y} ({self.last.name})"
        )


def without_period(question: str) -> str:
    """Without "including the exam period": which days count, not what is asked for."""
    return _TEACHING.sub(" ", _WIDE.sub(" ", question))


FindRow = Callable[[str, Sequence[Row], str], Row | None]


def periods_in(
    question: str, rows: Sequence[Row], scopes: Sequence[str], find_row: FindRow
) -> list[Period] | None:
    """[]: the question names no semester. None: it does, and the rows do not say when it is."""
    out = []
    for scope in scopes:
        first = find_row("start of classes", rows, scope)
        last = find_row("last day of teaching", rows, scope)
        if _WIDE.search(question):
            last = find_row("end-term examinations", rows, scope) or last
        if first is None or last is None or first.days[0] > last.days[-1]:
            return None
        out.append(Period(scope, first, last))
    return out


def inside(periods: Sequence[Period], rows: Sequence[Row]) -> list[Row]:
    return [r for r in rows if any(p.has(r) for p in periods)]


def outside_note(count: int) -> str:
    if not count:
        return ""
    entries = "entry is" if count == 1 else "entries are"
    return (
        f"{count} more {entries} outside these dates. Ask for the whole academic year to see "
        "everything."
    )
