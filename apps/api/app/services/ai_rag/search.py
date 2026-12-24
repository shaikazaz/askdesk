"""Semantic search with the AI's own search texts (DECISIONS D90).

Each text is embedded and searched (pgvector, services/search.py) and the best pieces of every
sub-question take turns, so one part of a question can't crowd out another. A document needs no
common word with the question. Every piece comes through the one permission filter."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Document
from app.providers.base import Embedder
from app.services.context import build_context
from app.services.permissions import Viewer, document_filter
from app.services.reading import LABEL_TOKENS, _cost, _digest, _pieces
from app.services.retrieve import embed_many
from app.services.search import (
    SearchHit,
    SearchResult,
    hybrid_search,
    rows_to_parents,
    search_in_document,
)

MAX_LISTED = 40  # documents shown to the planner
MAX_QUERIES = 8  # searched in one round
MAX_PIECES = 14  # read in one round
CLOSE = 3  # of the best pieces, these also bring their neighbours


async def listed_documents(session: AsyncSession, viewer: Viewer, preview: bool) -> list[Document]:
    """The documents this person may see, newest first, for the planner."""
    rows = await session.scalars(
        select(Document)
        .where(document_filter(viewer, preview_drafts=preview))
        .order_by(Document.doc_date.desc().nulls_last(), Document.id)
        .limit(MAX_LISTED)
    )
    return list(rows.all())


async def search_texts(
    session: AsyncSession,
    viewer: Viewer,
    groups: Sequence[Sequence[str]],
    *,
    documents: Sequence[Document] = (),
    settings: Settings,
    embedder: Embedder,
    preview: bool,
) -> list[SearchHit]:
    """groups: the search texts of each sub-question. Best pieces first, in turns. documents:
    the ones the planner picked from the list; they get their own search, never the only one."""
    turns = []
    for place in range(max((len(g) for g in groups), default=0)):
        turns += [g[place] for g in groups if place < len(g)]
    queries = [q for q in dict.fromkeys(" ".join(t.split()) for t in turns) if q][:MAX_QUERIES]
    vectors = await embed_many(embedder, queries)
    lists: list[list[SearchHit]] = []
    for query, vector in zip(queries, vectors, strict=True):
        found: SearchResult = await hybrid_search(
            session, viewer, query, vector, settings=settings, preview_drafts=preview
        )
        found = await rows_to_parents(
            session,
            viewer,
            found,
            depth=settings.SEARCH_VECTOR_TOP_K,
            top_n=settings.SEARCH_TOP_N,
            preview_drafts=preview,
        )
        lists.append(found.candidates)
    asked = list(zip(queries, vectors, strict=True))
    for document in documents[:3]:
        lists.append(
            await search_in_document(
                session, viewer, document.id, asked, settings=settings, preview_drafts=preview
            )
        )
    out: dict[uuid.UUID, SearchHit] = {}
    for place in range(max((len(x) for x in lists), default=0)):
        for hits in lists:
            if place < len(hits):
                out.setdefault(hits[place].chunk.id, hits[place])
    return await _with_neighbours(session, viewer, list(out.values()), preview)


async def _with_neighbours(
    session: AsyncSession, viewer: Viewer, hits: list[SearchHit], preview: bool
) -> list[SearchHit]:
    """After the best pieces the ones beside them: a table goes on in the next piece, and one
    row of three was missing when only the piece with the other two was read."""
    pieces: dict[uuid.UUID, list] = {}
    beside: list[SearchHit] = []
    for hit in hits[:CLOSE]:
        if hit.document.id not in pieces:
            pieces[hit.document.id] = await _pieces(session, viewer, hit.document.id, preview)
        row = pieces[hit.document.id]
        at = next((i for i, c in enumerate(row) if c.id == hit.chunk.id), None)
        for i in () if at is None else (at + 1, at - 1):
            if 0 <= i < len(row):
                beside.append(SearchHit(row[i], hit.document, 0.0, None, None, None))
    ordered = [*hits[:CLOSE], *beside, *hits[CLOSE:]]
    out: dict[uuid.UUID, SearchHit] = {}
    for hit in ordered:
        out.setdefault(hit.chunk.id, hit)
    return list(out.values())


async def whole_document(
    session: AsyncSession, viewer: Viewer, hit: SearchHit, budget: int, preview: bool
) -> list[SearchHit]:
    """For a summary: the document from its first to its last page, shortened to fit."""
    pieces = await _pieces(session, viewer, hit.document.id, preview)
    if sum(_cost(c) for c in pieces) <= budget:
        return [SearchHit(c, hit.document, 0.0, None, None, None) for c in pieces]
    return _digest(hit, pieces, budget)


def new_pieces(hits: Sequence[SearchHit], read: set[uuid.UUID], budget: int) -> list[SearchHit]:
    """The best pieces nobody has read yet, within the token budget."""
    fresh, left = [], budget
    for hit in hits:
        cost = _cost(hit.chunk)
        if hit.chunk.id in read or cost > left or len(fresh) >= MAX_PIECES:
            continue
        left -= cost
        fresh.append(hit)
    used = {s.chunk_id for s in build_context(fresh, budget=budget + 99 * LABEL_TOKENS).sources}
    return [h for h in fresh if h.chunk.id in used]
