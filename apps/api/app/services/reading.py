"""What the AI reads for one question (SPEC D4; DECISIONS D81, D100).

The search finds the right document almost always. This module decides which parts of the best
documents fit into one request (about 6,000 tokens on Groq's free plan):

1. a short document is read completely, in page order;
2. of a long one: the pieces closest to the question, and of its tables only the rows that fit
   the question (the same words or meaning, or a month the question names);
3. for "summarise this document": the start of every part of it.

Table rows are written once with their column names ("Event | Date | Day") instead of repeating
the names in every row: the same facts in about half the tokens.
Every chunk comes from permissions.visible_chunks(): the one permission filter (SPEC D1).
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.ingest.chunking import count_tokens
from app.models import Chunk
from app.services.context import Context, build_context
from app.services.permissions import Viewer, visible_chunks
from app.services.search import ROW_MARKER, SearchHit, search_in_document

LABEL_TOKENS = 25  # "[S3] Title · 2026-01-12 · page 4", about
MAX_SOURCES = 18
PROSE_TOKENS = 60  # a table piece with more text than this is read as text
READ_DOCUMENTS = 3  # how many of the best documents are read beyond their best pieces
_SUMMARY = re.compile(
    r"\b(?:summar(?:y|ies|i[sz]e[ds]?|i[sz]ing)|overview|gist|tl;?dr|"
    r"(?:main|key|important) (?:points?|ideas?|takeaways?|findings?)|"
    r"what (?:is|does) (?:this|the|that) [\w ]{0,40}(?:about|say|cover)\??$)",
    re.I,
)
_MONTH_NAMES = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|(?:in|of|during|from|to|and|\d)\s+may"
    r"|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
    re.I,
)

_DATE = r"\d{1,2}[./-]\d{1,2}[./-]\d{4}"
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
# a cell "05.10.2026 08.10.2026" is printed on two lines: the first and the last day
_FROM_TO = re.compile(rf"({_DATE})\s+(?={_DATE})|\b({_WEEKDAY})\s+(?={_WEEKDAY}\b)", re.I)

Asked = Sequence[tuple[str, Sequence[float] | None]]


@dataclass
class Reading:
    context: Context  # what the AI reads
    best: Context  # the search's own best pieces, best first
    hits: list[SearchHit] = field(default_factory=list)  # the pieces in `context`


def is_summary_question(question: str) -> bool:
    return bool(_SUMMARY.search(question.strip()))


# --- tables -----------------------------------------------------------------------------------


def is_row(chunk) -> bool:
    """A single table row, stored beside the piece that holds the whole table (SPEC D9)."""
    return ROW_MARKER in (chunk.embed_text or "")


def columns_of(chunk) -> list[str]:
    return chunk.embed_text.split(ROW_MARKER, 1)[1].split("\n", 1)[0].strip().split(", ")


def table_title(chunk) -> str:
    """The heading of the table, the last part of the row's first line: "Odd Semester"."""
    return chunk.embed_text.split("\n", 1)[0].rsplit(" \u00b7 ", 1)[-1].strip()


def row_values(line: str, columns: Sequence[str]) -> str | None:
    """ "Event: Exam, Date: 01.05.2027 03.05.2027" -> "Exam | 01.05.2027 to 03.05.2027"; None when
    the line is not such a row."""
    pattern = ", ".join(rf"{re.escape(c)}: (.*?)" for c in columns)
    match = re.fullmatch(pattern, line.strip(), re.S)
    if match is None:
        return None
    return " | ".join(
        _FROM_TO.sub(lambda m: f"{m[1] or m[2]} to ", v.strip()) for v in match.groups()
    )


@dataclass
class Piece:
    """One text piece of a document and the table rows printed in it."""

    chunk: Chunk
    rows: dict[str, Chunk] = field(default_factory=dict)  # line -> its row chunk
    repeated: set[str] = field(default_factory=set)  # rows that the piece before has already

    def text(self, wanted: set[uuid.UUID] | None = None) -> str:
        """The piece with short tables; wanted: only these rows (None: all of them)."""
        out: list[str] = []
        columns: list[str] = []
        title = ""
        for line in self.chunk.content.splitlines():
            if line.strip() in self.repeated:
                continue
            row = self.rows.get(line.strip())
            if row is None:
                out.append(line)
                columns = []
                continue
            if wanted is not None and row.id not in wanted:
                continue
            names = columns_of(row)
            values = row_values(line, names)
            if values is None:
                out.append(line)
                continue
            if table_title(row) != title:
                title = table_title(row)
                columns = []
                if title not in out:
                    out.append(title)
            if names != columns:
                out.append("Table columns: " + " | ".join(names))
                columns = names
            out.append(values)
        return "\n".join(out)

    def row_text(self, row_id: uuid.UUID) -> str:
        line, row = next((x, r) for x, r in self.rows.items() if r.id == row_id)
        return row_values(line, columns_of(row)) or line

    def hit(self, document, wanted: set[uuid.UUID] | None = None) -> SearchHit:
        c = self.chunk
        part = SimpleNamespace(
            id=c.id,
            content=self.text(wanted),
            page=c.page,
            section=c.section,
            is_ocr=c.is_ocr,
            chunk_index=c.chunk_index,
        )
        return SearchHit(part, document, 0.0, None, None, None)


def pieces_of(chunks: Sequence[Chunk]) -> list[Piece]:
    """The text pieces in reading order, each with its own table rows."""
    pieces = [Piece(c) for c in chunks if not is_row(c)]
    rows: dict[str, list[Chunk]] = {}  # the same line can be a row of two tables
    for chunk in chunks:
        if is_row(chunk):
            rows.setdefault(chunk.content.strip(), []).append(chunk)
    for piece in pieces:
        for line in {x.strip() for x in piece.chunk.content.splitlines()} & rows.keys():
            if rows[line]:
                piece.rows[line] = rows[line].pop(0)
            else:
                piece.repeated.add(line)
    return pieces


async def load_pieces(
    session: AsyncSession, viewer: Viewer, document_id: uuid.UUID, preview: bool
) -> list[Piece]:
    rows = await session.scalars(
        visible_chunks(viewer, preview_drafts=preview)
        .where(Chunk.document_id == document_id)
        .order_by(Chunk.chunk_index)
    )
    return pieces_of(rows.all())


def months_in(question: str) -> set[int]:
    names = {m[1].split()[-1][:3].lower() for m in _MONTH.finditer(question)}
    return {i for i, name in enumerate(_MONTH_NAMES, start=1) if name in names}


def in_months(line: str, months: set[int]) -> bool:
    """Does the row print a date in one of these months?"""
    numbers = {int(m) for m in re.findall(r"\b\d{1,2}[./-](\d{1,2})[./-](?:20)?\d{2}\b", line)}
    numbers |= {int(m) for m in re.findall(r"\b20\d{2}-(\d{2})-\d{2}\b", line)}
    return bool(months & (numbers | months_in(line)))


# --- choosing ---------------------------------------------------------------------------------


def cost(hit: SearchHit) -> int:
    return count_tokens(hit.chunk.content) + LABEL_TOKENS


def digest(pieces: Sequence[Piece], document, budget: int) -> list[SearchHit]:
    """The start of every part of a long document, so a summary covers all of it."""
    step = max(1, -(-len(pieces) // MAX_SOURCES))  # neighbouring pieces share one source
    groups = [pieces[i : i + step] for i in range(0, len(pieces), step)]
    room = max(30, budget // len(groups) - LABEL_TOKENS) // step
    out = []
    for group in groups:
        texts = []
        for piece in group:
            whole = piece.text()
            words = whole.split(" ")
            while len(words) > 5 and count_tokens(" ".join(words)) > room:
                words = words[: max(5, int(len(words) * 0.85))]
            short = " ".join(words)
            texts.append(short if len(short) >= len(whole) else short + " ...")
        hit = group[0].hit(document)
        hit.chunk.content = "\n".join(texts)
        out.append(hit)
    return out


def closest_parts(
    pieces: Sequence[Piece],
    ranked: Sequence[uuid.UUID],
    document,
    *,
    months: set[int],
    budget: int,
    slots: int,
) -> list[SearchHit]:
    """The parts of a long document that fit the budget, best first by `ranked` (chunk ids of
    pieces and of single rows). Rows in a month the question names come before the others, and
    the text before and after the best piece comes along: a rule often goes on there."""
    home = {row.id: p for p in pieces for row in p.rows.values()}
    whole = {p.chunk.id: p for p in pieces}
    named = [
        row.id for p in pieces for line, row in p.rows.items() if months and in_months(line, months)
    ]
    chosen: dict[uuid.UUID, set[uuid.UUID]] = {}  # piece -> its rows
    left = budget
    order = [p.chunk.id for p in pieces]
    at = order.index(ranked[0]) if ranked and ranked[0] in whole else None
    beside = [] if at is None else order[max(0, at - 1) : at] + order[at + 1 : at + 2]
    for one in dict.fromkeys([*ranked[:3], *named, *beside, *ranked]):
        piece = home.get(one) or whole.get(one)
        if piece is None:
            continue
        adding = {one}
        if one in home:
            price = count_tokens(piece.row_text(one))
        elif not piece.rows:
            price = count_tokens(piece.chunk.content)
        elif count_tokens(piece.text(set())) > PROSE_TOKENS:
            adding |= {row.id for row in piece.rows.values()}  # text with a small table in it
            price = count_tokens(piece.text())
        else:
            continue  # only a table: its rows are chosen one by one
        if piece.chunk.id not in chosen:
            price += LABEL_TOKENS
            if len(chosen) >= slots:
                continue
            if piece.rows:  # its headings and column names come along
                price += count_tokens(piece.text(set())) + 12
        if price > left:
            continue
        left -= price
        chosen.setdefault(piece.chunk.id, set()).update(adding)
    return [p.hit(document, chosen[p.chunk.id]) for p in pieces if p.chunk.id in chosen]


# --- the reading of one question --------------------------------------------------------------


async def read_documents(
    session: AsyncSession,
    viewer: Viewer,
    question: str,
    ranked: Sequence[SearchHit],
    *,
    asked: Asked,
    settings: Settings,
    budget: int,
    per_document: int,
    preview_drafts: bool = False,
) -> Reading:
    """ranked: the search result, best first. asked: the question and its parts with their
    vectors, to search inside one document."""
    best = build_context(
        ranked, budget=budget, max_sources=settings.SEARCH_TOP_N, max_per_document=per_document
    )
    by_id = {h.chunk.id: h for h in ranked}
    chosen = [by_id[s.chunk_id] for s in best.sources if s.chunk_id in by_id]
    if not settings.READ_WHOLE_DOCUMENTS or not chosen:
        return Reading(best, best, chosen)
    documents = {h.document.id: h.document for h in chosen}
    hits: list[SearchHit] = []
    left = budget
    for n, (document_id, document) in enumerate(documents.items()):
        own = [h for h in chosen if h.document.id == document_id]
        # a long document leaves places for the pieces of the other ones
        others = [h for h in chosen if h.document.id in list(documents)[n + 1 :]]
        slots = max(1, MAX_SOURCES - len(hits) - len(others))
        if n >= READ_DOCUMENTS:
            room = left  # the later ones bring only the pieces the search chose
        else:
            pieces = await load_pieces(session, viewer, document_id, preview_drafts)
            if n == 0 and is_summary_question(question):
                own = [p.hit(document) for p in pieces]
                if sum(map(cost, own)) > budget:
                    own = digest(pieces, document, budget)
                    context = build_context(own, budget=budget + MAX_SOURCES * LABEL_TOKENS)
                    return Reading(context, best, own)
            # the best document may take two thirds, the next ones half of what is left
            room = left if len(documents) == 1 else left * 2 // 3 if n == 0 else left // 2
            own = [p.hit(document) for p in pieces]
            if sum(map(cost, own)) > left or len(own) > slots:
                found = await search_in_document(
                    session,
                    viewer,
                    document_id,
                    asked,
                    settings=settings,
                    preview_drafts=preview_drafts,
                    single_rows=True,
                )
                own = closest_parts(
                    pieces,
                    [h.chunk.id for h in found],
                    document,
                    months=months_in(question),
                    budget=room,
                    slots=slots,
                )
            else:
                room = left
        for hit in own:
            if cost(hit) <= room and len(hits) < MAX_SOURCES:
                hits.append(hit)
                room -= cost(hit)
                left -= cost(hit)
    context = build_context(hits, budget=budget + MAX_SOURCES * LABEL_TOKENS)
    used = {s.chunk_id for s in context.sources}
    return Reading(context, best, [h for h in hits if h.chunk.id in used])
