"""What the AI reads for one question (SPEC D4; DECISIONS D81, D100).

The search finds the right document almost always. This module decides which parts of the best
documents fit into one request (about 6,000 tokens on Groq's free plan):

1. a short document is read completely, in page order;
2. of a long one: the pieces and the table rows closest to the question, best first, then the
   rows of the months it names. The rows that the question describes (a department, a label
   such as "tentative", a period) are chosen by code first: services/rag/context/row_filter.py;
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
from app.models import Chunk
from app.services.authentication.permissions import Viewer, visible_chunks
from app.services.documents.profiles import applies_of
from app.services.rag.chunking.chunking import count_tokens, split_sentences
from app.services.rag.context.context import Context, build_context
from app.services.rag.context.coverage import word_to_find
from app.services.rag.context.row_filter import (
    Chosen,
    Record,
    choose_rows,
    columns_of,
    in_months,
    is_row,
    months_in,
    plain,
    records_of,
    row_values,
    table_title,
)
from app.services.rag.retrieval.search import SearchHit, search_in_document

LABEL_TOKENS = 25  # "[S3] Title · 2026-01-12 · page 4", about
MAX_SOURCES = 18
BEST_FIRST = 20  # the closest pieces and rows, before the rows of a named month
BESIDE_A_LIST = 1500  # tokens for other text when code found every row of a list
PROSE_TOKENS = 60  # a table piece with more text than this is read as text
READ_DOCUMENTS = 3  # how many of the best documents are read beyond their best pieces
_SUMMARY = re.compile(
    r"\b(?:summar(?:y|ies|i[sz]e[ds]?|i[sz]ing)|overview|gist|tl;?dr|"
    r"(?:main|key|important) (?:points?|ideas?|takeaways?|findings?)|"
    r"what (?:is|does) (?:this|the|that) [\w ]{0,40}(?:about|say|cover)\??$)",
    re.I,
)
# D106: a document this much further from the question than the best one is about something else.
# Measured on 71 earlier questions: a second document that an answer cited was at most 0.07 away.
OTHER_TOPIC = 0.12
Asked = Sequence[tuple[str, Sequence[float] | None]]


@dataclass
class Reading:
    context: Context  # what the AI reads
    best: Context  # the search's own best pieces, best first
    hits: list[SearchHit] = field(default_factory=list)  # the pieces in `context`
    notes: list[str] = field(default_factory=list)  # what code already did, told to the AI
    pieces: list["Piece"] = field(default_factory=list)  # all of the best document
    chosen: Chosen = field(default_factory=Chosen)  # its rows that the question asks for
    whole: bool = True  # was the best document read completely?
    word_on: list[int] = field(default_factory=list)  # every page with the word asked for

    @property
    def records(self) -> list[Record]:
        return records_in(self.pieces)


def is_summary_question(question: str) -> bool:
    return bool(_SUMMARY.search(question.strip()))


# --- tables -----------------------------------------------------------------------------------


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


_PAGE_COLUMN = re.compile(r"page(?:s| no\.?| number)?", re.I)
_CONTENTS_LINE = re.compile(r"\.{4,}\s*\d+\s*$")
_ASKS_CONTENTS = re.compile(r"\b(?:index|table of contents|which (?:page|section|chapter))\b", re.I)


def is_contents(piece: Piece) -> bool:
    """D108: a part of the table of contents. It names every topic and says nothing about it, so
    in a long document it only takes places from the pages it points at."""
    lines = [x for x in piece.chunk.content.splitlines() if x.strip()]
    if len(piece.rows) >= 3:
        last = [(columns_of(row)[-1], line) for line, row in piece.rows.items()]
        return all(_PAGE_COLUMN.fullmatch(c) and re.search(r"\d\s*$", x) for c, x in last)
    return len(lines) >= 5 and sum(bool(_CONTENTS_LINE.search(x)) for x in lines) > len(lines) / 2


def records_in(pieces: Sequence[Piece]) -> list[Record]:
    """Every table row of these pieces, in reading order."""
    rows = [x for p in pieces for x in p.rows.items()]
    return records_of(sorted(rows, key=lambda x: x[1].chunk_index))


async def load_pieces(
    session: AsyncSession, viewer: Viewer, document_id: uuid.UUID, preview: bool
) -> list[Piece]:
    rows = await session.scalars(
        visible_chunks(viewer, preview_drafts=preview)
        .where(Chunk.document_id == document_id)
        .order_by(Chunk.chunk_index)
    )
    return pieces_of(rows.all())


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
    exact: Chosen | None = None,
    holding: Sequence[uuid.UUID] = (),
) -> list[SearchHit]:
    """The parts of a long document that fit the budget: the rows the question names exactly,
    the best of `ranked` (chunk ids of pieces and of single rows), the rows of the months it
    names, then the rest. holding: the pieces with the word whose every mention is asked for;
    they come first. The text before and after the best piece comes along: a rule often
    goes on there."""
    exact = exact or Chosen()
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
    wanted = [row.id for p in pieces for row in p.rows.values() if row.id in exact.wanted]
    wanted.sort(key=lambda one: one not in named)  # its rows of a named month first
    best = [*wanted, *holding, *ranked[:3], *beside, *ranked[:BEST_FIRST]]
    for one in dict.fromkeys([*best, *named, *ranked]):
        piece = home.get(one) or whole.get(one)
        if piece is None or one in exact.left_out:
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


def rows_notes(exact: Chosen, read: Context) -> list[str]:
    """Tells the AI that the filter is done, but only when every row found a place."""
    if not (exact.is_list or len(exact.fits) > 1) or any(
        r.text not in read.text for r in exact.fits
    ):
        return []
    names = " or ".join(repr(n.strip()) for n in dict.fromkeys(exact.names))
    notes = [f"every table row for {names} is in the sources ({len(exact.fits)} rows): "
             "look at each one"] if names else []  # fmt: skip
    for title in exact.whole_tables:
        notes.append(
            f"the label stands in the title {title!r}: it holds for every row of that "
            "table. Name the table once; AskDesk writes its rows below your answer"
        )
    if exact.around:
        rows = "; ".join(r.name for r in exact.around)
        notes.append(f"these started before the period asked for, name them last: {rows}")
    return notes


# --- the reading of one question --------------------------------------------------------------


def about_the_question(hits: Sequence[SearchHit], named: Sequence[str]) -> list[SearchHit]:
    """D106: the pieces without those of clearly unrelated documents, which only took places
    from the best one. Kept: documents the question names, changes of the best document, and
    documents for one branch or year (the answer says who each is for: 9E E1)."""
    first = hits[0].document
    closest: dict[uuid.UUID, float] = {}
    for h in hits:
        if h.similarity is not None:
            closest[h.document.id] = max(closest.get(h.document.id, 0.0), h.similarity)

    def stays(document) -> bool:
        near = closest.get(document.id)
        if document.id == first.id or document.title in named or near is None:
            return True
        related = first.id == getattr(document, "amends_id", None) or (
            document.id == getattr(first, "amends_id", None)
        )
        # the website stores "everyone" as {"programmes": [], ...}: that is no branch (D107)
        for_some = any(
            not applies_of(getattr(d, "applies_to", None)).everyone for d in (document, first)
        )
        return related or for_some or closest.get(first.id, 0.0) - near <= OTHER_TOPIC

    return [h for h in hits if stays(h.document)]


def _was_read(piece: Piece, word: str, context: Context) -> bool:
    """Is every sentence of the piece that has the word in front of the AI? Pieces overlap, so
    another piece can have it."""
    read = plain(context.text)
    said = split_sentences(piece.text())
    return all(plain(s) in read for s in said if word in plain(s))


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
    meanings: Sequence[str] = (),
    named: Sequence[str] = (),
) -> Reading:
    """ranked: the search result, best first. asked: the question and its parts with their
    vectors, to search inside one document. meanings: of the abbreviations in the question.
    named: the titles of the documents that the question names."""
    best = build_context(
        ranked, budget=budget, max_sources=settings.SEARCH_TOP_N, max_per_document=per_document
    )
    by_id = {h.chunk.id: h for h in ranked}
    chosen = [by_id[s.chunk_id] for s in best.sources if s.chunk_id in by_id]
    if not settings.READ_WHOLE_DOCUMENTS or not chosen:
        return Reading(best, best, chosen)
    chosen = about_the_question(chosen, named)
    documents = {h.document.id: h.document for h in chosen}
    hits: list[SearchHit] = []
    filters: list[Chosen] = []
    first: tuple[list[Piece], Chosen] = [], Chosen()  # of the best document
    whole, word = True, plain(word_to_find(question))
    holding: list[Piece] = []  # D107: "every mention of ...": the pieces of it with that word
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
            records = records_in(pieces)
            exact = choose_rows(" ; ".join([question, *meanings]), records, document.title)
            if n == 0:
                first = pieces, exact
                if word.strip():
                    holding = [p for p in pieces if word in plain(p.chunk.content)]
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
                size = room
                whole = whole and n > 0
                # one question, one list: a shorter prompt leaves the AI more room to answer
                if exact.is_list and len(asked) == 1:
                    rows = sum(count_tokens(r.text) for r in records if r.id in exact.wanted)
                    size = min(room, rows + BESIDE_A_LIST)
                contents = not _ASKS_CONTENTS.search(question)
                own = closest_parts(
                    [p for p in pieces if not (contents and is_contents(p))],
                    [h.chunk.id for h in found],
                    document,
                    months=months_in(question),
                    budget=size,
                    slots=slots,
                    exact=exact,
                    holding=[p.chunk.id for p in holding] if n == 0 else [],
                )
            else:
                room = left
            filters.append(exact)
        for hit in own:
            if cost(hit) <= room and len(hits) < MAX_SOURCES:
                hits.append(hit)
                room -= cost(hit)
                left -= cost(hit)
    context = build_context(hits, budget=budget + MAX_SOURCES * LABEL_TOKENS)
    used = {s.chunk_id for s in context.sources}
    notes = [note for exact in filters for note in rows_notes(exact, context)]
    unread = [p for p in holding if not _was_read(p, word, context)]
    word_on = sorted({p.chunk.page for p in holding if p.chunk.page})
    if holding and not unread:
        notes.append(f"every passage of the document with {word.strip()!r} is in the sources")
    read = [h for h in hits if h.chunk.id in used]
    return Reading(context, best, read, notes, *first, whole, word_on)
