"""Table rows as records: the cells, the title and the page of every row (DECISIONS D83, D100).

The reader stores a row as one line, "Details: Last Day of Teaching, Date: 30.11.2026, Day:
Monday" (rag/extraction/parsing.py). Here it becomes a record again, with the title it stands under.
Used by app/trace_document.py, the report that shows how a file was read."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.services.rag.grounding.datecheck import find_dates
from app.services.rag.retrieval.search import SearchHit

_CELL = re.compile(r",\s+(?=[^,:]{1,70}:\s)")
_MAX_TITLE = 100


def cells_of(line: str) -> dict[str, str]:
    """{"Name of the Event": "NSS Day", "Day": "Thursday"} of a table row as it is stored
    (services/rag/extraction/parsing.py); {} for a line that is no row."""
    cells = {}
    for part in _CELL.split(line.strip()):
        name, sep, value = part.partition(": ")
        if not sep or not name.strip() or not value.strip():
            return {}
        cells[name.strip()] = value.strip()
    return cells if len(cells) > 1 else {}


@dataclass(frozen=True)
class Row:
    hit: SearchHit
    text: str
    cells: dict[str, str] = field(hash=False)
    under: str = ""  # the title of its table

    @property
    def table(self) -> tuple:
        """Rows of one table have the same one, also over a page break."""
        first = next(iter(self.cells), "")
        return self.hit.document.id, self.under or self.hit.chunk.section, first


def rows_of(hits: Sequence[SearchHit]) -> list[Row]:
    """Every row of one document once (neighbouring pieces share a row), each with the title
    line above it. A sentence with a date is a row without cells: other code compares dates."""
    rows: list[Row] = []
    seen: set[tuple[str, str]] = set()
    for hit in hits:
        under, columns = "", None
        for line in hit.chunk.content.splitlines():
            cells = cells_of(line)
            if not cells:
                if find_dates(line):
                    if (line, "") not in seen:
                        seen.add((line, ""))
                        rows.append(Row(hit, line, {}, under))
                elif len(line) <= _MAX_TITLE and not re.match(r"\s*note\b", line, re.I):
                    under, columns = line.strip(), None
                continue
            first = next(iter(cells))
            if columns is not None and first != columns:
                under = ""  # another table with no title of its own
            columns = first
            if (line, under) not in seen:
                seen.add((line, under))
                rows.append(Row(hit, line, cells, under))
    return rows
