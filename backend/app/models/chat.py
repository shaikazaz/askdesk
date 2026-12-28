import datetime as dt
import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, CreatedAt, Timestamps, UUIDPk, WorkspaceScoped, check_in

MESSAGE_ROLES = ("user", "assistant")
# clarify: SPEC D12; personal / refused: 9E E2 (own records / someone else's, fixed reply)
ANSWER_TYPES = ("answer", "not_found", "verified", "error", "clarify", "personal", "refused")
RATINGS = ("up", "down")
# SPEC G1: why an answer got a thumbs-down
FEEDBACK_REASONS = ("wrong", "outdated", "not_my_question", "incomplete", "other")
# SPEC F1: the staff queue shows open -> in_progress (a staff member took it) -> answered.
ESCALATION_STATUSES = ("open", "in_progress", "answered")


class Conversation(UUIDPk, WorkspaceScoped, Timestamps, Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_user_id_updated_at", "user_id", "updated_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str | None] = mapped_column(String(200))


class Message(UUIDPk, WorkspaceScoped, CreatedAt, Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(check_in("role", MESSAGE_ROLES), name="role"),
        CheckConstraint(
            "answer_type IS NULL OR " + check_in("answer_type", ANSWER_TYPES), name="answer_type"
        ),
        Index("ix_messages_conversation_id_created_at", "conversation_id", "created_at"),
        Index("ix_messages_workspace_id_created_at", "workspace_id", "created_at"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    standalone_question: Mapped[str | None] = mapped_column(Text)  # SPEC D3 rewrite
    # 9G TR7: "preview" (staff draft preview) or "reask" ("Not my question"): not counted
    # in the Insights numbers
    origin: Mapped[str | None] = mapped_column(String(10))
    # Saved with every assistant answer (SPEC E4).
    answer_type: Mapped[str | None] = mapped_column(String(20))
    citations: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    prompt_tokens: Mapped[int | None]
    completion_tokens: Mapped[int | None]
    latency_ms: Mapped[int | None]
    # 9E E6: when the first answer text reached the student (= latency_ms if shown at once)
    first_token_ms: Mapped[int | None]
    provider: Mapped[str | None] = mapped_column(String(30))
    model: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str | None] = mapped_column(String(30))
    # The search hits the answer was built from (or that were too weak): title, date, page,
    # chunk id. An escalation copies them so staff see what was tried (SPEC F1). Only
    # documents this asker could see are listed (the one permission filter).
    sources_tried: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    # messages -> verified_answers -> escalations -> messages is a cycle, so this FK is
    # added after the tables exist (use_alter).
    verified_answer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("verified_answers.id", ondelete="SET NULL", use_alter=True)
    )


class Feedback(UUIDPk, WorkspaceScoped, Timestamps, Base):
    """SPEC G1: one thumbs up/down per user and answer; changing it updates the row."""

    __tablename__ = "feedback"
    __table_args__ = (
        UniqueConstraint("message_id", "user_id"),
        CheckConstraint(check_in("rating", RATINGS), name="rating"),
        CheckConstraint("reason IS NULL OR " + check_in("reason", FEEDBACK_REASONS), name="reason"),
        # a reason (and its note) belongs to a thumbs-down only
        CheckConstraint(
            "rating = 'down' OR (reason IS NULL AND comment IS NULL)", name="reason_only_down"
        ),
        Index("ix_feedback_workspace_id_updated_at", "workspace_id", "updated_at"),
    )

    message_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    rating: Mapped[str] = mapped_column(String(4))
    reason: Mapped[str | None] = mapped_column(String(20))
    comment: Mapped[str | None] = mapped_column(Text)  # optional words with a thumbs-down


class Escalation(UUIDPk, WorkspaceScoped, Timestamps, Base):
    __tablename__ = "escalations"
    __table_args__ = (
        CheckConstraint(check_in("status", ESCALATION_STATUSES), name="status"),
        Index(
            "ix_escalations_workspace_id_status_created_at", "workspace_id", "status", "created_at"
        ),
        Index("ix_escalations_user_id_created_at", "user_id", "created_at"),
        # One escalation per answer: pressing the button twice must not queue it twice.
        Index(
            "uq_escalations_message_id",
            "message_id",
            unique=True,
            postgresql_where=text("message_id IS NOT NULL"),
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    question: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)  # extra details from the student
    sources_tried: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String(15), server_default=text("'open'"))
    taken_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    taken_at: Mapped[dt.datetime | None]
    answer: Mapped[str | None] = mapped_column(Text)
    answered_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    answered_at: Mapped[dt.datetime | None]  # response time = answered_at - created_at
    email_sent_at: Mapped[dt.datetime | None]


class ReviewBatch(UUIDPk, WorkspaceScoped, CreatedAt, Base):
    """SPEC G3: a weekly blind review. `items` maps the CSV's row ids (R01, R02, ...) to the
    answers. Staff download the CSV without model names; only admins get the key."""

    __tablename__ = "review_batches"
    __table_args__ = (
        Index("ix_review_batches_workspace_id_created_at", "workspace_id", "created_at"),
    )

    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    days: Mapped[int]
    items: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
