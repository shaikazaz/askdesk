"""Publishing a document version (SPEC B4, B5, B7, A9), shared by the API and the demo seed.

Publishing locks every version of the document (always in id order, so two requests can't
deadlock). If another version is published, it becomes "replaced" and its verified answers
"needs_review", in the same transaction. The caller commits.
"""

import uuid

from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import utcnow
from app.models import Chunk, Document, VerifiedAnswer, VerifiedAnswerSource
from app.services import audit
from app.services.demo_only import is_synthetic_test
from app.services.documents.document_states import InvalidStatusChange, change_status
from app.services.rag.query.vocabulary import refresh_vocabulary

NOT_FOUND = "Document not found."
REVIEW_STATUSES = ("approved", "proposed")  # verified answers that must be checked again


async def lock_group(
    session: AsyncSession, workspace_id: uuid.UUID, version_group_id: uuid.UUID
) -> list[Document]:
    """Lock every version of one document. Publishing and new versions of the same group
    then run one at a time."""
    rows = await session.execute(
        select(Document)
        .where(
            Document.workspace_id == workspace_id,
            Document.version_group_id == version_group_id,
        )
        .order_by(Document.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def mark_linked_answers(
    session: AsyncSession, workspace_id: uuid.UUID, doc: Document, reason: str
) -> int:
    """Verified answers that rely on `doc` must be checked again (SPEC B5, F4)."""
    result = await session.execute(
        update(VerifiedAnswer)
        .where(
            VerifiedAnswer.workspace_id == workspace_id,
            VerifiedAnswer.status.in_(REVIEW_STATUSES),
            VerifiedAnswer.id.in_(
                select(VerifiedAnswerSource.verified_answer_id).where(
                    VerifiedAnswerSource.document_id == doc.id,
                    VerifiedAnswerSource.workspace_id == workspace_id,
                )
            ),
        )
        .values(status="needs_review", review_reason=reason)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0  # type: ignore[attr-defined]


# 9C C2: a verified answer whose question is this close (cosine, bge-m3) to a chunk of a
# newly published document is checked again. Measured on the demo eval set (DECISIONS D41):
# at 0.55 a question's right document reaches it 69% of the time, an unrelated one 13%.
STALE_MIN_SIMILARITY = 0.55


async def mark_close_answers(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    doc: Document,
    *,
    min_similarity: float = STALE_MIN_SIMILARITY,
) -> int:
    """9C C2: a corrigendum (a separate circular) or a new calendar never replaces the
    verified answer's own source, so only the wording tells: approved answers whose question
    is close to any chunk of the new document need review."""
    close_chunk = exists(
        select(Chunk.id).where(
            Chunk.document_id == doc.id,
            Chunk.workspace_id == workspace_id,
            Chunk.embedding.is_not(None),
            Chunk.embedding.cosine_distance(VerifiedAnswer.question_embedding)
            <= 1 - min_similarity,
        )
    )
    date = doc.doc_date.strftime("%d %b %Y") if doc.doc_date else "no date"
    result = await session.execute(
        update(VerifiedAnswer)
        .where(
            VerifiedAnswer.workspace_id == workspace_id,
            VerifiedAnswer.status == "approved",
            VerifiedAnswer.is_knowledge_gap.is_(False),
            VerifiedAnswer.question_embedding.is_not(None),
            close_chunk,
        )
        .values(
            status="needs_review",
            review_reason=f'A new document "{doc.title}" ({date}) may change this answer.',
        )
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0  # type: ignore[attr-defined]


async def publish(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    document_id: uuid.UUID,
    version_group_id: uuid.UUID,
    stale_similarity: float = STALE_MIN_SIMILARITY,
    refuse_synthetic: bool = False,
) -> Document:
    """Publish a draft; replace the published version of the same group. Raises AppError
    (404, 409) or InvalidStatusChange (409). Does not commit."""
    group = await lock_group(session, workspace_id, version_group_id)
    doc = next((d for d in group if d.id == document_id), None)
    if doc is None:  # deleted while we waited for the lock
        raise AppError(404, "not_found", NOT_FOUND)
    if doc.status != "draft":
        raise InvalidStatusChange(doc.status, "published")
    if doc.doc_date is None:
        raise AppError(409, "doc_date_required", "Set the document date before publishing.")
    if refuse_synthetic and await is_synthetic_test(session, doc.id):  # 9E E5
        raise AppError(
            409,
            "synthetic_test_document",
            "This is a synthetic test document. It can't be published on the public server.",
        )
    if doc.pii_findings and doc.pii_confirmed_at is None:
        raise AppError(
            409,
            "personal_data_not_confirmed",
            "This document seems to contain personal data. Check it and confirm before publishing.",
        )
    old = next((d for d in group if d.status == "published"), None)
    if old is not None and old.version > doc.version:
        raise AppError(
            409, "newer_version_published", "A newer version of this document is already published."
        )

    if old is not None:
        change_status(old, "replaced")
        await session.flush()  # free the group's one "published" slot before taking it
        needs_review = await mark_linked_answers(
            session,
            workspace_id,
            old,
            f'Source "{old.title}" (version {old.version}) was replaced by version {doc.version}.',
        )
        audit.record(
            session,
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action="replace",
            target_type="document",
            target_id=old.id,
            details={
                "title": old.title,
                "version": old.version,
                "replaced_by": str(doc.id),
                "new_version": doc.version,
                "verified_answers_needing_review": needs_review,
            },
        )
    change_status(doc, "published")
    doc.published_at = utcnow()
    doc.published_by = actor_user_id
    await session.flush()
    close_answers = await mark_close_answers(
        session, workspace_id, doc, min_similarity=stale_similarity
    )
    audit.record(
        session,
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        action="publish",
        target_type="document",
        target_id=doc.id,
        details={
            "title": doc.title,
            "version": doc.version,
            "replaces": str(old.id) if old else None,
            "close_verified_answers_needing_review": close_answers,
        },
    )
    await session.flush()
    await refresh_vocabulary(session, workspace_id)  # SPEC D7: new words, old ones gone
    return doc
