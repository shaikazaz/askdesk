"""Serving approved verified answers when the LLM can't be used (SPEC E5, E6).

Used in two cases: the workspace's daily LLM cap is reached (verified-answers-only mode)
and every LLM provider failed. Only a very close question matches
(VERIFIED_MATCH_MIN_SIMILARITY, cosine on the question embeddings).
Prompt 6 (SPEC F3) adds matching before every answer, the feature flag and near-miss rules.

Permission (SPEC D1): an answer is skipped if any of its source documents is not visible
to the viewer (for example a staff-only or replaced document), using the one filter.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import and_, exists, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, VerifiedAnswer, VerifiedAnswerSource
from app.services.permissions import Viewer, document_filter


@dataclass(frozen=True)
class VerifiedMatch:
    id: uuid.UUID
    question: str
    answer: str
    similarity: float


async def find_verified_answer(
    session: AsyncSession,
    viewer: Viewer,
    vector: Sequence[float] | None,
    *,
    min_similarity: float,
) -> VerifiedMatch | None:
    if vector is None:
        return None
    hidden_source = exists(
        select(VerifiedAnswerSource.document_id)
        .join(Document, Document.id == VerifiedAnswerSource.document_id)
        .where(
            VerifiedAnswerSource.verified_answer_id == VerifiedAnswer.id,
            not_(document_filter(viewer)),
        )
    )
    distance = VerifiedAnswer.question_embedding.cosine_distance(list(vector))
    row = (
        await session.execute(
            select(VerifiedAnswer, (1 - distance).label("similarity"))
            .where(
                and_(
                    VerifiedAnswer.workspace_id == viewer.workspace_id,
                    VerifiedAnswer.status == "approved",
                    VerifiedAnswer.question_embedding.is_not(None),
                    not_(hidden_source),
                )
            )
            .order_by(distance, VerifiedAnswer.id)
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    answer, similarity = row
    if float(similarity) < min_similarity:
        return None
    return VerifiedMatch(
        id=answer.id, question=answer.question, answer=answer.answer, similarity=float(similarity)
    )
