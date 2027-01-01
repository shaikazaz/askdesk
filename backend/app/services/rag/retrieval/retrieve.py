"""Retrieval for one question (SPEC D2, D5-D13): everything between the question and the
ranked chunks the answer is built from.

The answer path (rag/generation/answer.py) and the evaluation runner (evaluation/scripts/run.py)
both call `retrieve()`, so the eval scores measure exactly what students get.

Every search goes through hybrid_search(), which reads only permissions.visible_chunks():
the one permission filter (SPEC D1).
"""

import datetime as dt
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.models import Document
from app.providers.base import Embedder, EmbeddingError
from app.services.authentication.permissions import Viewer, document_filter
from app.services.rag.query.dates import days_pattern, resolve_dates
from app.services.rag.query.focus import focus_ranking, named_documents, question_parts, years_asked
from app.services.rag.query.glossary import expand, load_terms, unused_terms
from app.services.rag.query.query_rewrite import SearchRewrite, is_clean
from app.services.rag.query.query_text import HINGLISH_STOP_WORDS
from app.services.rag.query.vocabulary import correct_typos, unknown_words
from app.services.rag.reranking.rerank import RERANK_IN, apply_order
from app.services.rag.retrieval.catalog import (
    CatalogEntry,
    build_catalog,
    catalog_text,
    is_list_question,
)
from app.services.rag.retrieval.editions import asks_for_old, current_editions, older_editions
from app.services.rag.retrieval.search import (
    SearchResult,
    date_search,
    diversify,
    hybrid_search,
    merge_results,
    rows_to_parents,
    search_in_document,
)

log = get_logger("app.services.rag.retrieval.retrieve")
MAX_NAMED = 3  # documents named in one question that get reserved places

# (question, notes) -> the LLM's search rewrite, or None (SPEC D6)
Rewriter = Callable[[str, list[str]], Awaitable[SearchRewrite | None]]


@dataclass
class Retrieval:
    result: SearchResult
    weak: bool  # too weak to call the LLM (SPEC E3)
    queries: list[str] = field(default_factory=list)  # the texts that were searched
    corrections: dict[str, str] = field(default_factory=dict)  # D7: wrong -> right
    glossary: list[tuple[str, str]] = field(default_factory=list)  # D8: (term, meaning) used
    date_notes: list[str] = field(default_factory=list)  # D10: '"tomorrow" = Tuesday 3 ...'
    rewrite: SearchRewrite | None = None  # D6: the LLM's clean query and variants
    rewrite_skipped: bool = False  # D6: a short clean question needs no rewrite
    catalog: list[CatalogEntry] = field(default_factory=list)  # D13: for list questions
    catalog_text: str | None = None
    parts: list[str] = field(default_factory=list)  # D80: the question's parts, searched too
    named: list[str] = field(default_factory=list)  # D80: titles of the documents it names
    years: set[int] | None = None  # D80: the academic years it is about (None: any)
    per_document: int = 0  # chunks of one document the context may take
    # D81: the question and its parts with their vectors, to search inside one document
    asked: list[tuple[str, Sequence[float] | None]] = field(default_factory=list)

    @property
    def catalog_titles(self) -> list[str]:
        return [e.title for e in self.catalog]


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
    rewriter: Rewriter | None = None,
    reranker=None,  # (question, top hits) -> order (0-based) or None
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
    rewrite = None
    skipped = False
    if settings.QUERY_REWRITE and rewriter is not None and settings.QUERY_REWRITE_ONLY_IF_UNSURE:
        rewriter_later, rewriter = rewriter, None  # decided after the first search
    else:
        rewriter_later = None
    if settings.QUERY_REWRITE and rewriter is not None:  # D6
        unknown = await unknown_words(session, viewer.workspace_id, question)
        hinglish = any(w.lower() in HINGLISH_STOP_WORDS for w in question.split())
        changed = bool(corrections) or bool(glossary) or hinglish
        skipped = settings.QUERY_REWRITE_SKIP_CLEAN and is_clean(
            question, unknown=unknown, changed=changed
        )
        if not skipped:
            notes = [f"{t} means {m}" for t, m in glossary]
            notes += hints.notes if hints is not None else []
            rewrite = await rewriter(question, notes)
            if rewrite is not None:
                queries += [q for q in rewrite.queries(question) if q not in queries]
    # D80: each part of a question with several is searched on its own too
    parts = question_parts(text) if settings.SEARCH_PARTS else []
    main = len(queries)
    queries += [p for p in parts if p not in queries]
    parts_end = len(queries)
    # the rewritten queries count less in the merge (SPEC D6, measured)
    weights = [1.0] * len(queries)
    if rewrite is not None:
        own = set(rewrite.queries(question))
        weights = [settings.QUERY_REWRITE_WEIGHT if q in own else 1.0 for q in queries]
    if vector is None:
        vectors = await embed_many(embedder, queries)
    else:
        vectors = [list(vector), *await embed_many(embedder, queries[1:])]
    results = [
        await hybrid_search(session, viewer, q, v, settings=settings, preview_drafts=preview_drafts)
        for q, v in zip(queries, vectors, strict=True)
    ]
    if rewriter_later is not None:  # D6, only when the first search is unsure
        first = merge_results(results, k=settings.SEARCH_RRF_K, top_n=settings.SEARCH_TOP_N)
        best = first.best_similarity or 0.0
        if best < settings.QUERY_REWRITE_UNSURE_BELOW:
            notes = [f"{t} means {m}" for t, m in glossary]
            notes += hints.notes if hints is not None else []
            rewrite = await rewriter_later(question, notes)
            extra = [q for q in rewrite.queries(question) if q not in queries] if rewrite else []
            if extra:
                more = await embed_many(embedder, extra)
                for q, v in zip(extra, more, strict=True):
                    results.append(
                        await hybrid_search(
                            session, viewer, q, v, settings=settings, preview_drafts=preview_drafts
                        )
                    )
                    queries.append(q)
                    weights.append(settings.QUERY_REWRITE_WEIGHT)
        else:
            skipped = True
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
            weights.append(1.0)
    # only the whole question decides if the search is weak: a fragment ("and what time") says
    # nothing about the topic
    weak = all(_is_weak(r, settings) for i, r in enumerate(results) if not main <= i < parts_end)
    merged = merge_results(
        results, k=settings.SEARCH_RRF_K, top_n=settings.SEARCH_TOP_N, weights=weights
    )
    if settings.TABLE_ROW_PARENTS:  # D9: a row finds the table, its full chunk answers
        merged = await rows_to_parents(
            session,
            viewer,
            merged,
            depth=settings.SEARCH_VECTOR_TOP_K,
            top_n=settings.SEARCH_TOP_N,
            preview_drafts=preview_drafts,
        )
    if settings.LLM_RERANK and reranker is not None:  # optional, off by default
        top = merged.candidates[:RERANK_IN]
        order = await reranker(question, top)
        if order:
            ordered = apply_order(top, order) + merged.candidates[RERANK_IN:]
            merged = replace(merged, candidates=ordered, hits=ordered[: settings.SEARCH_TOP_N])
    per_document = settings.CONTEXT_MAX_CHUNKS_PER_DOC + (1 if len(parts) > 1 else 0)
    years, named_titles = None, []
    asked = [(queries[i], v) for i, v in enumerate(vectors) if i == 0 or main <= i < parts_end]
    if settings.SEARCH_FOCUS and today is not None:  # D80
        years = years_asked(text, today)
        documents = (
            await session.execute(
                select(Document.id, Document.title, Document.doc_date).where(
                    document_filter(viewer, preview_drafts=preview_drafts)
                )
            )
        ).all()
        titles = {row.id: row.title for row in documents}
        named = named_documents(text, titles.items(), years)
        if asks_for_old(question):
            old = set()
        else:  # D83: an amended edition is published beside the first one
            old = older_editions([d for d in documents if d.id in named])
        named = [n for n in named if n not in old][:MAX_NAMED]
        named_titles = [titles[n] for n in named]
        best = [
            (
                await search_in_document(
                    session, viewer, n, asked, settings=settings, preview_drafts=preview_drafts
                )
            )[:per_document]
            for n in named
        ]
        ranked = focus_ranking(
            merged.candidates,
            best,
            title_of=lambda h: h.document.title or "",
            key_of=lambda h: h.chunk.id,
            years=years,
        )
        ranked = current_editions(question, ranked)
        merged = replace(merged, candidates=ranked, hits=ranked[: settings.SEARCH_TOP_N])
    if settings.SEARCH_DIVERSIFY:
        merged = diversify(
            merged,
            max_per_document=per_document,
            top_n=settings.SEARCH_TOP_N,
        )
    catalog: list[CatalogEntry] = []
    text_of_catalog = None
    if settings.DOCUMENT_CATALOG and today is not None and is_list_question(question):
        catalog = await build_catalog(
            session, viewer, question, today, preview_drafts=preview_drafts
        )
        text_of_catalog = catalog_text(catalog, question, today)
    if corrections:
        log.info("typos_corrected", count=len(corrections))
    return Retrieval(
        result=merged,
        # a list question with documents to list is never "weak" (SPEC D13)
        weak=not catalog and weak,
        queries=queries,
        corrections=corrections,
        glossary=glossary,
        date_notes=hints.notes if hints is not None else [],
        rewrite=rewrite,
        rewrite_skipped=skipped,
        catalog=catalog,
        catalog_text=text_of_catalog,
        parts=parts,
        named=named_titles,
        years=years,
        per_document=per_document,
        asked=asked,
    )
