import datetime as dt
import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import (
    EMBED_DIM,
    Base,
    CreatedAt,
    Timestamps,
    UUIDPk,
    WorkspaceScoped,
    check_in,
)

VERIFIED_STATUSES = ("proposed", "approved", "rejected", "needs_review", "archived")


class VerifiedAnswer(UUIDPk, WorkspaceScoped, Timestamps, Base):
    """One revision of a verified answer (SPEC F2). Editing adds a new revision to the same
    group that needs approval again; approving it archives the group's older revisions.

    A knowledge gap (is_knowledge_gap) is a question the documents can't answer: it has no
    answer to approve, is never served, stays "proposed" while open and is archived when
    closed or when an answer for its group is approved.
    """

    __tablename__ = "verified_answers"
    __table_args__ = (
        CheckConstraint(check_in("status", VERIFIED_STATUSES), name="status"),
        # SPEC F2: a different staff member must approve (also checked in code with a 403).
        CheckConstraint(
            "approved_by IS NULL OR proposed_by IS NULL OR approved_by <> proposed_by",
            name="no_self_approval",
        ),
        Index("ix_verified_answers_workspace_id_status", "workspace_id", "status"),
        # At most one approved (served) revision and one pending proposal per group.
        Index(
            "uq_verified_answers_group_id_approved",
            "group_id",
            unique=True,
            postgresql_where=text("status = 'approved'"),
        ),
        Index(
            "uq_verified_answers_group_id_proposed",
            "group_id",
            unique=True,
            postgresql_where=text("status = 'proposed' AND NOT is_knowledge_gap"),
        ),
        Index(
            "ix_verified_answers_question_embedding_hnsw",
            "question_embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"question_embedding": "vector_cosine_ops"},
        ),
    )

    group_id: Mapped[uuid.UUID] = mapped_column(index=True)  # = id of revision 1
    revision: Mapped[int] = mapped_column(server_default=text("1"))
    question: Mapped[str] = mapped_column(Text)
    question_embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIM))  # SPEC F3
    answer: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(15), server_default=text("'proposed'"))
    is_knowledge_gap: Mapped[bool] = mapped_column(server_default=text("false"))
    review_reason: Mapped[str | None] = mapped_column(Text)
    escalation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("escalations.id", ondelete="SET NULL")
    )
    proposed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[dt.datetime | None]
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    rejected_at: Mapped[dt.datetime | None]
    reject_reason: Mapped[str | None] = mapped_column(Text)

    def __init__(self, **kw: object) -> None:
        # Revision 1 starts its own group: group_id = its own id.
        kw.setdefault("id", uuid.uuid4())
        kw.setdefault("group_id", kw["id"])
        super().__init__(**kw)


class VerifiedAnswerSource(WorkspaceScoped, CreatedAt, Base):
    """Links a verified answer to the documents it relies on (SPEC F4: needs_review on replace)."""

    __tablename__ = "verified_answer_sources"

    verified_answer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verified_answers.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True, index=True
    )
