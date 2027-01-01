"""Hybrid search (SPEC D2): vector top 40 + keyword top 40 -> RRF (k=60) -> top 8.

- Vector: cosine distance on chunks.embedding (pgvector HNSW index). An HNSW scan with a
  WHERE filter can stop before it finds enough allowed rows, so the iterative scan of
  pgvector >= 0.8 keeps going until the LIMIT is filled.
- Keyword: Postgres full-text search, websearch_to_tsquery('english', question) on the
  generated chunks.tsv column (GIN index), ranked by ts_rank_cd. That query needs EVERY
  word; if it finds nothing, an OR of the question's words is tried (SPEC D5), ranked the
  same way (chunks with more of the words come first).
- Reciprocal Rank Fusion: score = sum of 1 / (k + rank) over the lists a chunk is in.
  `hits` is the top 8; `candidates` is the whole fused list, so the context builder can
  skip extra chunks of one document and still fill 8 places (CONTEXT_MAX_CHUNKS_PER_DOC).
Both lists come from permissions.visible_chunks(): the one permission filter (SPEC D1).
"""

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from sqlalchemy import case, func, literal, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Chunk, Document
from app.services.authentication.permissions import Viewer, visible_chunks
from app.services.rag.query.query_text import without_frame_words, without_hinglish_stop_words


@dataclass(frozen=True)
class SearchHit:
    chunk: Chunk
    document: Document
    score: float  # RRF score
    vector_rank: int | None  # 1-based rank in the vector list, None if not in it
    keyword_rank: int | None
    similarity: float | None  # cosine similarity to the question (vector list only)


@dataclass(frozen=True)
class SearchResult:
    hits: list[SearchHit]
    vector_count: int
    keyword_count: int
    best_similarity: float | None
    candidates: list[SearchHit] = field(default_factory=list)  # all fused hits, best first
    # "all": every word matched; "any": only the OR fallback matched (D5); None: no match
    keyword_mode: str | None = None

    def is_weak(self, min_similarity: float, *, any_min_similarity: float = 0.0) -> bool:
        """Weak = nothing found, or no keyword match and no close vector match (SPEC E3).
        A match of only SOME words (OR fallback, D5) counts only with a vector match of at
        least `any_min_similarity`: "world cup" must not pass because one word matched."""
        if not self.hits:
            return True
        best = self.best_similarity
        if self.keyword_count > 0 and self.keyword_mode != "any":
            return False
        if self.keyword_count > 0 and best is not None and best >= any_min_similarity:
            return False
        return best is None or best < min_similarity


# Equal keyword ranks: the order of the document (see _vector_search)
TIES = (Chunk.chunk_index, Chunk.id)


def vector_query(
    viewer: Viewer,
    vector: Sequence[float],
    limit: int,
    preview_drafts: bool,
    document_id: uuid.UUID | None = None,
):
    distance = Chunk.embedding.cosine_distance(list(vector))
    query = (
        visible_chunks(viewer, preview_drafts=preview_drafts)
        .add_columns(Document, (1 - distance).label("similarity"))
        .where(Chunk.embedding.is_not(None))
        # 9C2 SE4: distance ONLY. With a tie-breaker column Postgres can't use the HNSW index
        # (proved with EXPLAIN: Seq Scan + Sort); ties are ordered in Python.
        .order_by(distance)
        .limit(limit)
    )
    return query if document_id is None else query.where(Chunk.document_id == document_id)


async def _vector_search(
    session: AsyncSession,
    viewer: Viewer,
    vector: Sequence[float],
    *,
    limit: int,
    ef_search: int,
    preview_drafts: bool,
    max_scan_tuples: int = 50_000,
    scan_mem_multiplier: int = 4,
    exact_below: int = 20_000,
) -> list[tuple[Chunk, Document, float]]:
    # Like SET LOCAL (is_local = true): lasts until the end of the current transaction only.
    # set_config takes a bound parameter, so no value is ever formatted into SQL (Semgrep).
    await session.execute(
        text("SELECT set_config('hnsw.ef_search', :value, true)"), {"value": str(int(ef_search))}
    )
    await session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    # 9C2 SE4: now that the index is really used, the iterative scan stops after this many
    # index entries (pgvector's default is 20000). Deleted and rolled-back chunks stay in the
    # index until VACUUM, so after a big reprocess (or a full test run) the default could stop
    # before the live rows. Bound it, but well above the default.
    await session.execute(
        text("SELECT set_config('hnsw.max_scan_tuples', :value, true)"),
        {"value": str(int(max_scan_tuples))},
    )
    # ... and it also stops when its memory (work_mem x this) is full
    await session.execute(
        text("SELECT set_config('hnsw.scan_mem_multiplier', :value, true)"),
        {"value": str(int(scan_mem_multiplier))},
    )
    # 9C2 SE4: a workspace with few chunks gets an exact scan (always the true nearest rows;
    # an approximate index walk over many dead or other-workspace entries can come back
    # short). Large workspaces use the HNSW index, which the query no longer blocks.
    size = await session.scalar(
        select(func.count()).select_from(Chunk).where(Chunk.workspace_id == viewer.workspace_id)
    )
    exact = (size or 0) < exact_below
    if exact:
        await session.execute(text("SET LOCAL enable_indexscan = off"))
    # Not in a "finally": when the student stops here, the connection is closed, and one more
    # command would hide the stop behind a database error. SET LOCAL ends with the transaction.
    rows = await session.execute(vector_query(viewer, vector, limit, preview_drafts))
    if exact:
        await session.execute(text("SET LOCAL enable_indexscan = on"))
    found = [(c, d, float(s)) for c, d, s in rows.all()]
    # Equal distances: the order of the document. Ids are random, so the same file uploaded
    # again would give the AI other rows (D101).
    found.sort(key=lambda r: (-r[2], r[0].chunk_index, str(r[0].id)))
    return found


async def question_lexemes(session: AsyncSession, question: str) -> list[str]:
    """The question's words as Postgres sees them: stemmed, stop words removed."""
    found = await session.scalar(
        select(func.tsvector_to_array(func.to_tsvector("english", question)))
    )
    return list(found or [])


def any_word_query(lexemes: list[str]) -> str:
    """to_tsquery text for an OR of lexemes (SPEC D5): 'a' | 'b'. Each lexeme is quoted,
    so no word can add tsquery operators."""
    quoted = ("'" + x.replace("\\", "\\\\").replace("'", "''") + "'" for x in lexemes)
    return " | ".join(quoted)


async def _keyword_search(
    session: AsyncSession,
    viewer: Viewer,
    question: str,
    *,
    limit: int,
    preview_drafts: bool,
    any_word: bool = False,
    min_share: float = 0.5,
    document_id: uuid.UUID | None = None,
) -> list[tuple[Chunk, Document]]:
    question = without_frame_words(question)  # 9F: "difference", "vs", "explain" ...
    if any_word:
        lexemes = await question_lexemes(session, without_hinglish_stop_words(question))
        if not lexemes:
            return []
        tsquery = func.to_tsquery("simple", any_word_query(lexemes))
        # Minimum should match: a chunk needs at least half of the words (D5); chunks that
        # match more words come first. One common word ("name", "phone") is not enough.
        matched = sum(
            (
                case(
                    (Chunk.tsv.op("@@")(func.to_tsquery("simple", any_word_query([x]))), 1), else_=0
                )
                for x in lexemes
            ),
            start=literal(0),
        )
        need = max(1, math.ceil(len(lexemes) * min_share))
        query = (
            visible_chunks(viewer, preview_drafts=preview_drafts)
            .add_columns(Document)
            .where(Chunk.tsv.op("@@")(tsquery), matched >= need)
            .order_by(matched.desc(), func.ts_rank_cd(Chunk.tsv, tsquery).desc(), *TIES)
            .limit(limit)
        )
    else:
        tsquery = func.websearch_to_tsquery("english", question)
        query = (
            visible_chunks(viewer, preview_drafts=preview_drafts)
            .add_columns(Document)
            .where(Chunk.tsv.op("@@")(tsquery))
            .order_by(func.ts_rank_cd(Chunk.tsv, tsquery).desc(), *TIES)
            .limit(limit)
        )
    if document_id is not None:
        query = query.where(Chunk.document_id == document_id)
    rows = await session.execute(query)
    return [(c, d) for c, d in rows.all()]


def rrf_merge(
    vector: list[tuple[Chunk, Document, float]],
    keyword: list[tuple[Chunk, Document]],
    *,
    k: int,
    top_n: int | None,
    keyword_weight: float = 1.0,
) -> list[SearchHit]:
    """top_n=None: every fused hit. keyword_weight scales the keyword list's RRF scores
    (a partial OR match, D5, counts less than a match of every word)."""
    found: dict = {}
    for rank, (chunk, doc, similarity) in enumerate(vector, start=1):
        found[chunk.id] = {
            "chunk": chunk,
            "document": doc,
            "score": 1 / (k + rank),
            "vector_rank": rank,
            "keyword_rank": None,
            "similarity": similarity,
        }
    for rank, (chunk, doc) in enumerate(keyword, start=1):
        entry = found.setdefault(
            chunk.id,
            {
                "chunk": chunk,
                "document": doc,
                "score": 0.0,
                "vector_rank": None,
                "keyword_rank": None,
                "similarity": None,
            },
        )
        entry["score"] += keyword_weight / (k + rank)
        entry["keyword_rank"] = rank
    # Ties (same score) keep a stable order: better vector rank, then keyword rank.
    ordered = sorted(
        found.values(),
        key=lambda e: (-e["score"], e["vector_rank"] or 10**6, e["keyword_rank"] or 10**6),
    )
    return [SearchHit(**e) for e in ordered[:top_n]]


async def hybrid_search(
    session: AsyncSession,
    viewer: Viewer,
    question: str,
    question_vector: Sequence[float] | None,
    *,
    settings: Settings,
    preview_drafts: bool = False,
) -> SearchResult:
    """question_vector may be None (embedding service down): keyword search only."""
    vector = (
        await _vector_search(
            session,
            viewer,
            question_vector,
            limit=settings.SEARCH_VECTOR_TOP_K,
            ef_search=settings.HNSW_EF_SEARCH,
            max_scan_tuples=settings.HNSW_MAX_SCAN_TUPLES,
            scan_mem_multiplier=settings.HNSW_SCAN_MEM_MULTIPLIER,
            exact_below=settings.VECTOR_EXACT_BELOW,
            preview_drafts=preview_drafts,
        )
        if question_vector is not None
        else []
    )
    keyword = await _keyword_search(
        session,
        viewer,
        question,
        limit=settings.SEARCH_KEYWORD_TOP_K,
        preview_drafts=preview_drafts,
    )
    mode = "all" if keyword else None
    if not keyword and settings.SEARCH_OR_FALLBACK:  # D5
        keyword = await _keyword_search(
            session,
            viewer,
            question,
            limit=settings.SEARCH_KEYWORD_TOP_K,
            preview_drafts=preview_drafts,
            any_word=True,
            min_share=settings.SEARCH_OR_MIN_SHARE,
        )
        mode = "any" if keyword else None
    weight = settings.SEARCH_OR_WEIGHT if mode == "any" else 1.0
    fused = rrf_merge(vector, keyword, k=settings.SEARCH_RRF_K, top_n=None, keyword_weight=weight)
    return SearchResult(
        hits=fused[: settings.SEARCH_TOP_N],
        candidates=fused,
        vector_count=len(vector),
        keyword_count=len(keyword),
        best_similarity=max((s for _, _, s in vector), default=None),
        keyword_mode=mode,
    )


def merge_results(
    results: list[SearchResult],
    *,
    k: int,
    top_n: int,
    weights: list[float] | None = None,
) -> SearchResult:
    """One ranking from several searches of the same question (the original, a typo-fixed
    one, rewrites: SPEC D6, D7): RRF over each search's fused list, each list's scores times
    its weight (default 1). A chunk keeps its best similarity; counts are summed, the best
    keyword mode wins."""
    if len(results) == 1:
        return results[0]
    weights = weights or [1.0] * len(results)
    found: dict = {}
    for result, weight in zip(results, weights, strict=True):
        for rank, hit in enumerate(result.candidates, start=1):
            entry = found.setdefault(hit.chunk.id, {"hit": hit, "score": 0.0, "best": rank})
            entry["score"] += weight / (k + rank)
            entry["best"] = min(entry["best"], rank)
            if hit.similarity is not None and (
                entry["hit"].similarity is None or hit.similarity > entry["hit"].similarity
            ):
                entry["hit"] = replace(entry["hit"], similarity=hit.similarity)
    ordered = sorted(found.values(), key=lambda e: (-e["score"], e["best"]))
    fused = [replace(e["hit"], score=e["score"]) for e in ordered]
    modes = {r.keyword_mode for r in results}
    sims = [r.best_similarity for r in results if r.best_similarity is not None]
    return SearchResult(
        hits=fused[:top_n],
        candidates=fused,
        vector_count=max(r.vector_count for r in results),
        keyword_count=sum(r.keyword_count for r in results),
        best_similarity=max(sims) if sims else None,
        keyword_mode="all" if "all" in modes else ("any" if "any" in modes else None),
    )


async def date_search(
    session: AsyncSession,
    viewer: Viewer,
    pattern: str,
    *,
    limit: int,
    preview_drafts: bool = False,
) -> SearchResult:
    """Chunks that mention one of the given days (SPEC D10), newest documents first, through
    the permission filter. Counted like a partial keyword match ("any"): it opens the
    weak-search gate only together with a fair vector match."""
    rows = await session.execute(
        visible_chunks(viewer, preview_drafts=preview_drafts)
        .add_columns(Document)
        .where(Chunk.content.op("~*")(pattern))
        .order_by(Document.doc_date.desc().nulls_last(), Chunk.chunk_index, Chunk.id)
        .limit(limit)
    )
    found = [(c, d) for c, d in rows.all()]
    fused = rrf_merge([], found, k=60, top_n=None)
    return SearchResult(
        hits=fused,
        candidates=fused,
        vector_count=0,
        keyword_count=len(found),
        best_similarity=None,
        keyword_mode="any" if found else None,
    )


def diversify(result: SearchResult, *, max_per_document: int, top_n: int) -> SearchResult:
    """At most `max_per_document` chunks of one document before every other document has
    had its turn; extra chunks move down the ranking, none is dropped. The context builder
    takes at most that many per document anyway (CONTEXT_MAX_CHUNKS_PER_DOC), so the
    ranking now shows what the answer is built from. Needed since a 34-row calendar adds
    34 row chunks (SPEC D9)."""
    first, later = [], []
    seen: dict = {}
    for hit in result.candidates:
        count = seen.get(hit.document.id, 0)
        (first if count < max_per_document else later).append(hit)
        seen[hit.document.id] = count + 1
    ordered = first + later
    return replace(result, candidates=ordered, hits=ordered[:top_n])


ROW_MARKER = "\nTable columns:"  # second line of a table row's embed_text (SPEC D9)

_PARENTS = text(
    """
    SELECT DISTINCT ON (r.id) r.id AS row_id, p.id AS parent_id
    FROM chunks AS r
    JOIN chunks AS p
      ON p.document_id = r.document_id
     AND p.id <> r.id
     AND strpos(p.embed_text, :marker) = 0
     AND strpos(p.content, r.content) > 0
    WHERE r.id = ANY(CAST(:ids AS uuid[]))
    ORDER BY r.id, p.chunk_index
    """
)


# A question that names a document also holds words that only point at it
IN_DOCUMENT_MIN_SHARE = 0.3


async def search_in_document(
    session: AsyncSession,
    viewer: Viewer,
    document_id: uuid.UUID,
    questions: Sequence[tuple[str, Sequence[float] | None]],
    *,
    settings: Settings,
    preview_drafts: bool = False,
    single_rows: bool = False,
) -> list[SearchHit]:
    """D80: the chunks of ONE document the question names, best first (for several searches,
    the best of each in turn), through the permission filter. A document has a few hundred
    chunks at most, so the vector scan is always exact. Rows of one calendar are close in
    meaning, so the words count as much: "last day of teaching" is one row of sixty.
    single_rows: table rows stay rows and are not replaced by the piece around them."""
    lists: list[list[SearchHit]] = []
    for question, vector in questions:
        found: list[tuple[Chunk, Document, float]] = []
        if vector is not None:
            rows = await session.execute(
                vector_query(
                    viewer, vector, settings.SEARCH_VECTOR_TOP_K, preview_drafts, document_id
                )
            )
            found = [(c, d, float(s)) for c, d, s in rows.all()]
            found.sort(key=lambda r: (-r[2], str(r[0].id)))
        words = await _keyword_search(
            session,
            viewer,
            question,
            limit=settings.SEARCH_KEYWORD_TOP_K,
            preview_drafts=preview_drafts,
            any_word=True,
            min_share=IN_DOCUMENT_MIN_SHARE,
            document_id=document_id,
        )
        hits = rrf_merge(found, words, k=settings.SEARCH_RRF_K, top_n=None)
        if single_rows:
            lists.append(hits)
            continue
        result = SearchResult(hits, len(hits), 0, hits[0].similarity if hits else None, hits)
        result = await rows_to_parents(
            session,
            viewer,
            result,
            depth=settings.SEARCH_VECTOR_TOP_K,
            top_n=settings.SEARCH_TOP_N,
            preview_drafts=preview_drafts,
        )
        lists.append(result.candidates)
    out: dict[uuid.UUID, SearchHit] = {}
    for place in range(max((len(x) for x in lists), default=0)):
        for hits in lists:
            if place < len(hits):
                out.setdefault(hits[place].chunk.id, hits[place])
    return list(out.values())


async def rows_to_parents(
    session: AsyncSession,
    viewer: Viewer,
    result: SearchResult,
    *,
    depth: int,
    top_n: int,
    preview_drafts: bool = False,
) -> SearchResult:
    """Small-to-big (SPEC D9): a table-row chunk finds the table, but the answer needs the
    rows around it ("list all holidays") and the table's title. Each row chunk in the top
    `depth` is replaced by the normal chunk of its document that contains it (its place in
    the ranking is kept; a parent already ranked higher is not repeated). Parents are read
    through the permission filter, like every chunk."""
    rows = [
        h.chunk.id for h in result.candidates[:depth] if ROW_MARKER in (h.chunk.embed_text or "")
    ]
    if not rows:
        return result
    pairs = (await session.execute(_PARENTS, {"ids": rows, "marker": ROW_MARKER})).all()
    parent_of = {r.row_id: r.parent_id for r in pairs}
    if not parent_of:
        return result
    loaded = await session.execute(
        visible_chunks(viewer, preview_drafts=preview_drafts)
        .add_columns(Document)
        .where(Chunk.id.in_(set(parent_of.values())))
    )
    parents = {c.id: (c, d) for c, d in loaded.all()}
    out: list[SearchHit] = []
    seen: set = set()
    for hit in result.candidates:
        parent = parents.get(parent_of.get(hit.chunk.id))
        if parent is not None:
            hit = replace(hit, chunk=parent[0], document=parent[1])
        if hit.chunk.id in seen:
            continue
        seen.add(hit.chunk.id)
        out.append(hit)
    return replace(result, candidates=out, hits=out[:top_n])
