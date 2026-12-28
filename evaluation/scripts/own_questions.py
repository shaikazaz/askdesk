"""Questions made by code from a document's own table rows and sentences (D81, SPEC H1).

For any document, of any kind: "is what stands in this document findable?" No AI writes the
questions or the answers, so nothing is invented and no quota is used: the expected answer is
copied from the text AskDesk read. That is also the limit of this check: a value the reader
got wrong is "expected" wrong too. So every question carries "needs_review": a person has to
look at the page before it counts as a verified test question.

    python -m evaluation.scripts.run --set auto --label today            (all published documents)
    python -m evaluation.scripts.run --set auto --titles "Handbook" --per-doc 20
"""

import datetime as dt
import random
import re
from collections.abc import Sequence

from app.models import Chunk, Document
from evaluation.scripts.dataset import EvalRow, Expect

_COLUMNS = re.compile(r"^Table columns:\s*(.+)$", re.M)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n(?=[A-Z0-9•-])")
_NUMBER = re.compile(r"(?<![\w.,/:-])\d[\d,]*(?:\.\d+)?(?![\w/:-]|\.\d)")
_SERIAL = re.compile(r"^(?:s\.?\s*no|sl\.?\s*no|no|#|sr)\b", re.I)


def row_cells(content: str, columns: Sequence[str]) -> dict[str, str]:
    """{"Holiday": "Deepavali", "Date": "29.10.2027"} from "Holiday: Deepavali, Date: ..."."""
    places = []
    at = 0
    for name in columns:
        found = content.find(f"{name}: ", at)
        if found >= 0:
            places.append((found, name))
            at = found + len(name)
    cells: dict[str, str] = {}
    if not places:
        return cells
    for (start, name), (end, _) in zip(places, [*places[1:], (len(content), "")], strict=True):
        cells[name] = content[start + len(name) + 2 : end].strip().rstrip(",")
    return cells


def _from_row(title: str, chunk: Chunk) -> tuple[str, str] | None:
    columns = _COLUMNS.search(chunk.embed_text or "")
    if not columns:
        return None
    names = [c.strip() for c in columns[1].split(",")]
    cells = {k: v for k, v in row_cells(chunk.content, names).items() if v}
    named = [
        (k, v) for k, v in cells.items() if not _SERIAL.match(k) and re.search("[a-z]", v, re.I)
    ]
    if not named or len(cells) < 2:
        return None
    (key, name), rest = named[0], [(k, v) for k, v in cells.items() if not _SERIAL.match(k)]
    values = [(k, v) for k, v in rest if k != key and len(v) <= 60]
    if not values or len(name) > 120:
        return None
    column, value = values[0]
    return f"In {title}, what is the {column} of {name}?", value


def _from_text(title: str, chunk: Chunk) -> list[tuple[str, str]]:
    out = []
    for sentence in _SENTENCE.split(chunk.content):
        sentence = " ".join(sentence.split())
        numbers = _NUMBER.findall(sentence)
        if not 8 <= len(sentence.split()) <= 35 or len(numbers) != 1:
            continue
        gap = _NUMBER.sub("which number", sentence, count=1).rstrip(".")
        out.append((f"In {title}: {gap}?", numbers[0]))
    return out


def make_rows(
    documents: Sequence[tuple[Document, Sequence[Chunk]]], *, per_document: int, today: dt.date
) -> list[EvalRow]:
    """The same questions every time for the same documents (the choice is seeded)."""
    rows: list[EvalRow] = []
    for document, chunks in documents:
        table, text = [], []
        for c in chunks:
            if _COLUMNS.search(c.embed_text or ""):
                made = _from_row(document.title, c)
                table += [(c, *made)] if made else []
            else:
                text += [(c, *made) for made in _from_text(document.title, c)]
        pick = random.Random(document.title)  # noqa: S311  (a sample, nothing secret)
        for group in (table, text):
            pick.shuffle(group)
        half = per_document // 2
        chosen = (
            table[: max(half, per_document - len(text))]
            + text[: max(half, per_document - len(table))]
        )
        for c, question, answer in chosen[:per_document]:
            rows.append(
                EvalRow(
                    id=f"own-{len(rows) + 1:04d}",
                    category="table" if _COLUMNS.search(c.embed_text or "") else "fact",
                    question=question,
                    expect=(Expect(document.title, c.page),),
                    answer_has=(answer,),
                    today=today,
                    note="needs_review",
                )
            )
    return rows
