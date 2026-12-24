"""What the AI reads for one question (SPEC D4; DECISIONS D81).

The search finds the right document almost always, but handing over its two best pieces lost
facts that stood one paragraph further. A person reads the whole document, so this does too,
as far as the free AI can take it (about 6,000 tokens in one request):

1. the best piece of every document the search chose;
2. the whole of the best documents, in page order, when they fit;
3. of a document that is too long: the pieces closest to the question, with their neighbours;
4. for "summarise this document": the start of every part of it, from the first page to the last.

`read_further` gives the next unread part, for a second look before saying "not found".
Every chunk comes from permissions.visible_chunks(): the one permission filter (SPEC D1).
"""

import datetime as dt
import re
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace

from sqlalchemy import case, func, literal
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.ingest.chunking import count_tokens
from app.models import Chunk, Document
from app.providers.base import Embedder
from app.services.context import Context, build_context
from app.services.evidence import ROW_DOCUMENTS, Evidence, current_pieces, gather
from app.services.meaning import Asked as Understood
from app.services.meaning import Meaning, find
from app.services.permissions import Viewer, visible_chunks
from app.services.plan import Plan, enough_words, finish_plan, other_dates, words_to_search
from app.services.retrieve import Retrieval
from app.services.rows import rows_of
from app.services.search import ROW_MARKER, SearchHit, any_word_query, search_in_document

LABEL_TOKENS = 25  # "[S3] Title · 2026-01-12 · page 4", about
MAX_SOURCES = 18
READ_DOCUMENTS = 3  # how many of the best documents are read beyond their best pieces
CLOSE_PIECES = 4  # of a long document: this many of the closest pieces get neighbours
_SUMMARY = re.compile(
    r"\b(?:summar(?:y|ies|i[sz]e[ds]?|i[sz]ing)|overview|gist|tl;?dr|"
    r"(?:main|key|important) (?:points?|ideas?|takeaways?|findings?)|"
    r"what (?:is|does) (?:this|the|that) [\w ]{0,40}(?:about|say|cover)\??$)",
    re.I,
)

Asked = Sequence[tuple[str, Sequence[float] | None]]


@dataclass
class Reading:
    context: Context  # what the AI reads
    best: Context  # the search's own best pieces, best first
    hits: list[SearchHit] = field(default_factory=list)  # the pieces in `context`
    whole: list[uuid.UUID] = field(default_factory=list)  # documents read completely

    @property
    def read(self) -> set[uuid.UUID]:
        return {h.chunk.id for h in self.hits}


def is_summary_question(question: str) -> bool:
    return bool(_SUMMARY.search(question.strip()))


async def _pieces(
    session: AsyncSession, viewer: Viewer, document_id: uuid.UUID, preview: bool
) -> list[Chunk]:
    """The document's text pieces in reading order (not the single table rows, SPEC D9: the
    pieces hold the same rows)."""
    rows = await session.scalars(
        visible_chunks(viewer, preview_drafts=preview)
        .where(Chunk.document_id == document_id)
        .order_by(Chunk.chunk_index)
    )
    return [c for c in rows.all() if ROW_MARKER not in (c.embed_text or "")]


def _cost(chunk) -> int:
    return (chunk.token_count or count_tokens(chunk.content)) + LABEL_TOKENS


class _Shelf:
    """The pieces taken so far, within the budget."""

    def __init__(self, budget: int) -> None:
        self.left = budget
        self.hits: dict[uuid.UUID, SearchHit] = {}

    def take(self, hit: SearchHit) -> bool:
        if hit.chunk.id in self.hits:
            return True
        cost = _cost(hit.chunk)
        if cost > self.left or len(self.hits) >= MAX_SOURCES:
            return False
        self.left -= cost
        self.hits[hit.chunk.id] = hit
        return True


def _in_order(hits: Sequence[SearchHit], order: Sequence[uuid.UUID]) -> list[SearchHit]:
    """Documents best first, the pieces of each from its first page to its last."""
    place = {d: i for i, d in enumerate(order)}
    return sorted(
        hits, key=lambda h: (place.get(h.document.id, len(place)), h.chunk.chunk_index or 0)
    )


def _finish(shelf: _Shelf, order: Sequence[uuid.UUID], budget: int) -> tuple[Context, list]:
    hits = _in_order(list(shelf.hits.values()), order)
    context = build_context(hits, budget=budget + MAX_SOURCES * LABEL_TOKENS)
    used = {s.chunk_id for s in context.sources}
    return context, [h for h in hits if h.chunk.id in used]


async def _closest(
    session, viewer, document_id, asked: Asked, pieces: Sequence[Chunk], settings, preview
) -> list[uuid.UUID]:
    """The pieces of a long document in the order worth reading: the closest to the question,
    their neighbours (a rule often goes on in the next piece), then the rest of the search."""
    ids = [c.id for c in pieces]
    found = await search_in_document(
        session, viewer, document_id, asked, settings=settings, preview_drafts=preview
    )
    ranked = [h.chunk.id for h in found if h.chunk.id in set(ids)]
    out = ranked[:CLOSE_PIECES]
    for one in ranked[:CLOSE_PIECES]:
        at = ids.index(one)
        out += [ids[i] for i in (at + 1, at - 1) if 0 <= i < len(ids)]
    return list(dict.fromkeys([*out, *ranked, *ids]))


def _digest(hit: SearchHit, pieces: Sequence[Chunk], budget: int) -> list[SearchHit]:
    """The start of every part of a long document, so a summary covers all of it."""
    step = max(1, -(-len(pieces) // MAX_SOURCES))  # neighbouring pieces share one source
    groups = [pieces[i : i + step] for i in range(0, len(pieces), step)]
    room = max(30, budget // len(groups) - LABEL_TOKENS) // step
    out = []
    for group in groups:
        texts = []
        for c in group:
            words = c.content.split(" ")
            while len(words) > 5 and count_tokens(" ".join(words)) > room:
                words = words[: max(5, int(len(words) * 0.85))]
            short = " ".join(words)
            texts.append(short if len(short) >= len(c.content) else short + " ...")
        first = group[0]
        part = SimpleNamespace(
            id=first.id,
            content="\n".join(texts),
            page=first.page,
            section=first.section,
            is_ocr=first.is_ocr,
            token_count=None,
            chunk_index=first.chunk_index,
        )
        out.append(SearchHit(part, hit.document, 0.0, None, None, None))
    return out


async def read_evidence(
    session: AsyncSession,
    viewer: Viewer,
    question: str,
    found: Retrieval,
    ranked: Sequence[SearchHit],
    *,
    settings: Settings,
    preview_drafts: bool = False,
) -> Evidence:
    """D83: what code can take itself from every text piece of the best documents
    (services/evidence.py)."""
    if not settings.EVIDENCE_BY_CODE:
        return Evidence()
    first: dict[uuid.UUID, SearchHit] = {}
    for hit in ranked:
        first.setdefault(hit.document.id, hit)
    out = {}
    for document_id, hit in list(first.items())[:ROW_DOCUMENTS]:
        pieces = await _pieces(session, viewer, document_id, preview_drafts)
        out[document_id] = [SearchHit(c, hit.document, 0.0, None, None, None) for c in pieces]
    evidence = gather(question, out, years=found.years, also=found.queries)
    await _look_for_other_dates(session, viewer, evidence.plan, out, found, preview_drafts)
    return evidence


async def _look_for_other_dates(
    session: AsyncSession,
    viewer: Viewer,
    plan: Plan | None,
    read: Mapping[uuid.UUID, Sequence[SearchHit]],
    found: Retrieval,
    preview: bool,
) -> None:
    checked = plan and (plan.complete or plan.disputed or plan.looked_up)
    if plan and checked and plan.kind not in ("check", "totals", "days"):
        same = await _same_facts(session, viewer, plan, read, preview)
        others = current_pieces({**read, **same}, found.years)
        plan.conflicts += other_dates(
            plan, [r for k in same if k in others for r in rows_of(same[k])]
        )


async def read_by_meaning(
    session: AsyncSession,
    viewer: Viewer,
    question: str,
    asked: Understood,
    found: Retrieval,
    evidence: Evidence,
    embedder: Embedder,
    *,
    preview_drafts: bool = False,
    today: dt.date | None = None,
) -> Meaning:
    """D91: the rows that mean what the AI understood (services/meaning.py), with the same
    care as the rows found by words: printed dates that can't be right are marked, and other
    documents with another date are shown."""
    meaning = await find(
        asked,
        question,
        evidence.pieces,
        embedder,
        relative=bool(found.date_notes),
        today=today,
    )
    plan = meaning.plan
    if plan and plan.kind in ("fields", "list", "overview"):
        finish_plan(plan, question, evidence.pieces)
        if plan.kind == "fields":  # a list of 20 events is not compared one by one
            await _look_for_other_dates(
                session, viewer, plan, evidence.pieces, found, preview_drafts
            )
    return meaning


SAME_FACT_PIECES = 20  # of all other documents, for one fact


async def _same_facts(
    session: AsyncSession,
    viewer: Viewer,
    plan: Plan,
    read: Collection[uuid.UUID],
    preview: bool,
) -> dict[uuid.UUID, list[SearchHit]]:
    """D86: rows answer without an AI only when no other document gives another date, so every
    document this person may see is searched for the same facts, not only the best five."""
    found: dict[uuid.UUID, dict[uuid.UUID, SearchHit]] = {}
    for groups in words_to_search(plan):
        queries = [func.to_tsquery("english", any_word_query(g)) for g in groups]
        share = sum((case((Chunk.tsv.op("@@")(q), 1), else_=0) for q in queries), literal(0))
        any_of = func.to_tsquery("english", any_word_query([w for g in groups for w in g]))
        rows = await session.execute(
            visible_chunks(viewer, preview_drafts=preview)
            .add_columns(Document)
            .where(
                Chunk.document_id.not_in(read),
                Chunk.tsv.op("@@")(any_of),
                share >= enough_words(len(groups)),
                func.coalesce(Chunk.embed_text, "").not_like(f"%{ROW_MARKER}%"),  # no single rows
            )
            .order_by(share.desc(), Document.doc_date.desc().nulls_last(), Chunk.id)
            .limit(SAME_FACT_PIECES)
        )
        for chunk, document in rows.all():
            hit = SearchHit(chunk, document, 0.0, None, None, None)
            found.setdefault(document.id, {})[chunk.id] = hit
    return {k: list(v.values()) for k, v in found.items()}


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
    needed: Sequence[SearchHit] = (),  # D83: read these before anything else
) -> Reading:
    best = build_context(
        ranked, budget=budget, max_sources=settings.SEARCH_TOP_N, max_per_document=per_document
    )
    by_id = {h.chunk.id: h for h in ranked}
    chosen = [by_id[s.chunk_id] for s in best.sources if s.chunk_id in by_id]
    if not settings.READ_WHOLE_DOCUMENTS or not (chosen or needed):
        return Reading(best, best, chosen)
    order = list(dict.fromkeys(h.document.id for h in chosen))
    first = {d: next(h for h in chosen if h.document.id == d) for d in order}

    if chosen and is_summary_question(question):
        pieces = await _pieces(session, viewer, order[0], preview_drafts)
        if sum(_cost(c) for c in pieces) > budget:
            hits = _digest(first[order[0]], pieces, budget)
            context = build_context(hits, budget=budget + MAX_SOURCES * LABEL_TOKENS)
            return Reading(context, best, hits)

    shelf, whole = _Shelf(budget), []
    for hit in needed:
        shelf.take(hit)
    order += [d for d in dict.fromkeys(h.document.id for h in needed) if d not in first]
    for hit in first.values():
        shelf.take(hit)
    for n, document_id in enumerate(order):
        if document_id not in first:
            continue
        if n < READ_DOCUMENTS:
            pieces = await _pieces(session, viewer, document_id, preview_drafts)
            hits = [
                SearchHit(c, first[document_id].document, 0.0, None, None, None) for c in pieces
            ]
            missing = [h for h in hits if h.chunk.id not in shelf.hits]
            if sum(_cost(h.chunk) for h in missing) <= shelf.left and (
                len(shelf.hits) + len(missing) <= MAX_SOURCES
            ):
                for h in missing:
                    shelf.take(h)
                whole.append(document_id)
                continue
            for h in chosen:  # its own best pieces before anything else
                if h.document.id == document_id:
                    shelf.take(h)
            # the best document may fill the rest; a later one takes no more than half
            floor = 0 if n == 0 and len(order) == 1 else shelf.left // (3 if n == 0 else 2)
            by_piece = {h.chunk.id: h for h in hits}
            for one in await _closest(
                session, viewer, document_id, asked, pieces, settings, preview_drafts
            ):
                if shelf.left - _cost(by_piece[one].chunk) < floor:
                    break
                shelf.take(by_piece[one])
        else:
            for h in chosen:
                if h.document.id == document_id:
                    shelf.take(h)
    context, hits = _finish(shelf, order, budget)
    return Reading(context, best, hits, whole)


async def read_further(
    session: AsyncSession,
    viewer: Viewer,
    ranked: Sequence[SearchHit],
    read: set[uuid.UUID],
    *,
    asked: Asked,
    settings: Settings,
    budget: int,
    preview_drafts: bool = False,
) -> Reading | None:
    """The next unread parts of the best documents, or None when they were read completely:
    then "not found" is the truth about them, not a gap in the search."""
    order = list(dict.fromkeys(h.document.id for h in ranked))[:READ_DOCUMENTS]
    first = {d: next(h for h in ranked if h.document.id == d) for d in order}
    shelf = _Shelf(budget)
    for n, document_id in enumerate(order):
        pieces = await _pieces(session, viewer, document_id, preview_drafts)
        unread = {c.id: c for c in pieces if c.id not in read}
        if not unread:
            continue
        floor = shelf.left // 4 if n + 1 < len(order) else 0
        for one in await _closest(
            session, viewer, document_id, asked, pieces, settings, preview_drafts
        ):
            if one not in unread:
                continue
            if shelf.left - _cost(unread[one]) < floor:
                break
            shelf.take(SearchHit(unread[one], first[document_id].document, 0.0, None, None, None))
    if not shelf.hits:
        return None
    context, hits = _finish(shelf, order, budget)
    return Reading(context, context, hits) if context.sources else None
