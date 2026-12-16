"""Retrieval for one question (SPEC D2, D5-D13): everything between the question and the
ranked chunks the answer is built from.

The answer path (services/answer.py) and the eval runner (app/evals/run.py) both call
`retrieve()`, so the eval scores measure exactly what students get.

Every search goes through hybrid_search(), which reads only permissions.visible_chunks():
the one permission filter (SPEC D1).
"""

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.providers.base import Embedder, EmbeddingError
from app.services.dates import days_pattern, resolve_dates
from app.services.glossary import expand, load_terms, unused_terms
from app.services.permissions import Viewer
from app.services.search import (
    SearchResult,
    date_search,
    diversify,
    hybrid_search,
    merge_results,
)
from app.services.vocabulary import correct_typos

log = get_logger("app.services.retrieve")


@dataclass
class Retrieval:
    result: SearchResult
    weak: bool  # too weak to call the LLM (SPEC E3)
    queries: list[str] = field(default_factory=list)  # the texts that were searched
    corrections: dict[str, str] = field(default_factory=dict)  # D7: wrong -> right
    glossary: list[tuple[str, str]] = field(default_factory=list)  # D8: (term, meaning) used
    date_notes: list[str] = field(default_factory=list)  # D10: '"tomorrow" = Tuesday 3 ...'


async def embed_one(embedder: Embedder, text: str) -> list[float] | None:
    try:
        (vector,) = await embedder.embed([text])
        return vector
    except EmbeddingError as exc:  # search still runs on keywords
        log.warning("question_embedding_failed", error=str(exc))
        return None


async def embed_many(embedder: Embedder, texts: list[str]) -> list[list[float] | None]:
    if not texts:
        return []
    try:
        return list(await embedder.embed(texts))
    except EmbeddingError as exc:
        log.warning("question_embedding_failed", error=str(exc))
        return [None] * len(texts)


def _is_weak(result: SearchResult, settings: Settings) -> bool:
    return result.is_weak(
        settings.SEARCH_MIN_SIMILARITY, any_min_similarity=settings.SEARCH_MIN_SIMILARITY_ANY
    )


async def retrieve(
    session: AsyncSession,
    viewer: Viewer,
    question: str,
    *,
    settings: Settings,
    embedder: Embedder,
    vector: Sequence[float] | None = None,
    today: dt.date | None = None,
    preview_drafts: bool = False,
) -> Retrieval:
    """vector: the question's embedding if the caller already has it (None: embed here).

    Searches the question as typed, plus a typo-corrected copy (D7) and a copy with the
    glossary meanings of its abbreviations (D8). The rankings are merged with RRF; the
    question is weak only if every search is weak."""
    queries = [question]
    corrections: dict[str, str] = {}
    glossary: list[tuple[str, str]] = []
    terms = await load_terms(session, viewer.workspace_id) if settings.GLOSSARY_EXPANSION else []
    text = question
    if settings.TYPO_CORRECTION:
        known = {w for term, _ in terms for w in term.split()}
        fix = await correct_typos(
            session,
            viewer.workspace_id,
            question,
            min_similarity=settings.TYPO_MIN_SIMILARITY,
            known=known,
        )
        if fix.corrections:
            text = fix.text
            corrections = fix.corrections
            queries.append(text)
    if terms:
        found = expand(text, terms)  # which terms the question uses
        useful = await unused_terms(session, viewer, found.used, preview_drafts=preview_drafts)
        expansion = expand(text, useful)
        glossary = found.used  # the LLM is told every meaning (SPEC D8)
        if expansion.used:
            queries.append(expansion.text)
    hints = resolve_dates(question, today) if settings.RELATIVE_DATES and today else None
    if hints is not None and hints.found:
        queries.append(hints.text)  # D10: "tomorrow (Tuesday 3 November 2026)"
    if vector is None:
        vectors = await embed_many(embedder, queries)
    else:
        vectors = [list(vector), *await embed_many(embedder, queries[1:])]
    results = [
        await hybrid_search(session, viewer, q, v, settings=settings, preview_drafts=preview_drafts)
        for q, v in zip(queries, vectors, strict=True)
    ]
    pattern = days_pattern(hints.days) if hints is not None else None
    if pattern:  # D10: chunks that mention the exact day(s)
        dated = await date_search(
            session,
            viewer,
            pattern,
            limit=settings.SEARCH_KEYWORD_TOP_K,
            preview_drafts=preview_drafts,
        )
        if dated.candidates:
            results.append(dated)
    merged = merge_results(results, k=settings.SEARCH_RRF_K, top_n=settings.SEARCH_TOP_N)
    if settings.SEARCH_DIVERSIFY:
        merged = diversify(
            merged,
            max_per_document=settings.CONTEXT_MAX_CHUNKS_PER_DOC,
            top_n=settings.SEARCH_TOP_N,
        )
    if corrections:
        log.info("typos_corrected", count=len(corrections))
    return Retrieval(
        result=merged,
        weak=all(_is_weak(r, settings) for r in results),
        queries=queries,
        corrections=corrections,
        glossary=glossary,
        date_notes=hints.notes if hints is not None else [],
    )
