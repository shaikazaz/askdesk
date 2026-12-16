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
from app.services.permissions import Viewer
from app.services.search import SearchResult, hybrid_search

log = get_logger("app.services.retrieve")


@dataclass
class Retrieval:
    result: SearchResult
    weak: bool  # too weak to call the LLM (SPEC E3)
    queries: list[str] = field(default_factory=list)  # the texts that were searched


async def embed_one(embedder: Embedder, text: str) -> list[float] | None:
    try:
        (vector,) = await embedder.embed([text])
        return vector
    except EmbeddingError as exc:  # search still runs on keywords
        log.warning("question_embedding_failed", error=str(exc))
        return None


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
    """vector: the question's embedding if the caller already has it (None: embed here)."""
    if vector is None:
        vector = await embed_one(embedder, question)
    result = await hybrid_search(
        session, viewer, question, vector, settings=settings, preview_drafts=preview_drafts
    )
    return Retrieval(
        result=result,
        weak=result.is_weak(
            settings.SEARCH_MIN_SIMILARITY,
            any_min_similarity=settings.SEARCH_MIN_SIMILARITY_ANY,
        ),
        queries=[question],
    )
