"""Hybrid search (SPEC D2): vector top 40 + keyword top 40 -> RRF (k=60) -> top 8.

- Vector: cosine distance on chunks.embedding (pgvector HNSW index). An HNSW scan with a
  WHERE filter can stop before it finds enough allowed rows, so the iterative scan of
  pgvector >= 0.8 keeps going until the LIMIT is filled.
- Keyword: Postgres full-text search, websearch_to_tsquery('english', question) on the
  generated chunks.tsv column (GIN index), ranked by ts_rank_cd.
- Reciprocal Rank Fusion: score = sum of 1 / (k + rank) over the lists a chunk is in.
  `hits` is the top 8; `candidates` is the whole fused list, so the context builder can
  skip extra chunks of one document and still fill 8 places (CONTEXT_MAX_CHUNKS_PER_DOC).
Both lists come from permissions.visible_chunks(): the one permission filter (SPEC D1).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import func, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Chunk, Document
from app.services.permissions import Viewer, visible_chunks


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

    def is_weak(self, min_similarity: float) -> bool:
        """Weak = nothing found, or no keyword match and no close vector match (SPEC E3)."""
        if not self.hits:
            return True
        if self.keyword_count > 0:
            return False
        return self.best_similarity is None or self.best_similarity < min_similarity


async def _vector_search(
    session: AsyncSession,
    viewer: Viewer,
    vector: Sequence[float],
    *,
    limit: int,
    ef_search: int,
    preview_drafts: bool,
) -> list[tuple[Chunk, Document, float]]:
    # SET LOCAL lasts until the end of the current transaction only.
    await session.execute(text(f"SET LOCAL hnsw.ef_search = {int(ef_search)}"))
    await session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    distance = Chunk.embedding.cosine_distance(list(vector))
    query = (
        visible_chunks(viewer, preview_drafts=preview_drafts)
        .add_columns(Document, (1 - distance).label("similarity"))
        .where(Chunk.embedding.is_not(None))
        .order_by(distance, Chunk.id)
        .limit(limit)
    )
    rows = await session.execute(query)
    return [(c, d, float(s)) for c, d, s in rows.all()]


async def _keyword_search(
    session: AsyncSession, viewer: Viewer, question: str, *, limit: int, preview_drafts: bool
) -> list[tuple[Chunk, Document]]:
    tsquery = func.websearch_to_tsquery("english", question)
    query = (
        visible_chunks(viewer, preview_drafts=preview_drafts)
        .add_columns(Document)
        .where(Chunk.tsv.op("@@")(tsquery))
        .order_by(func.ts_rank_cd(Chunk.tsv, tsquery).desc(), Chunk.id)
        .limit(limit)
    )
    rows = await session.execute(query)
    return [(c, d) for c, d in rows.all()]


def rrf_merge(
    vector: list[tuple[Chunk, Document, float]],
    keyword: list[tuple[Chunk, Document]],
    *,
    k: int,
    top_n: int | None,
) -> list[SearchHit]:
    """top_n=None: every fused hit."""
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
        entry["score"] += 1 / (k + rank)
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
    fused = rrf_merge(vector, keyword, k=settings.SEARCH_RRF_K, top_n=None)
    return SearchResult(
        hits=fused[: settings.SEARCH_TOP_N],
        candidates=fused,
        vector_count=len(vector),
        keyword_count=len(keyword),
        best_similarity=max((s for _, _, s in vector), default=None),
    )
