import datetime as dt
import uuid
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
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
from app.services.documents.categories import guess_category

DOCUMENT_STATUSES = ("processing", "draft", "failed", "published", "replaced", "unpublished")
VISIBILITIES = ("everyone", "staff")


class Document(UUIDPk, WorkspaceScoped, Timestamps, Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("workspace_id", "sha256"),  # SPEC B1: reject duplicates
        UniqueConstraint("version_group_id", "version"),
        CheckConstraint(check_in("status", DOCUMENT_STATUSES), name="status"),
        CheckConstraint(check_in("visibility", VISIBILITIES), name="visibility"),
        CheckConstraint("status <> 'published' OR doc_date IS NOT NULL", name="published_has_date"),
        # At most one published version per version group (SPEC B5).
        Index(
            "uq_documents_one_published_per_group",
            "version_group_id",
            unique=True,
            postgresql_where=text("status = 'published'"),
        ),
        Index("ix_documents_workspace_id_status", "workspace_id", "status"),
    )

    version_group_id: Mapped[uuid.UUID] = mapped_column(index=True)
    version: Mapped[int] = mapped_column(server_default=text("1"))
    title: Mapped[str] = mapped_column(String(300))
    original_filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(100), unique=True)  # random name on disk
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    page_count: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(20), server_default=text("'processing'"))
    visibility: Mapped[str] = mapped_column(String(10), server_default=text("'everyone'"))
    doc_date: Mapped[dt.date | None]
    failure_reason: Mapped[str | None] = mapped_column(Text)
    # 9C2 DO9: renewed every time the document is (re)processed; a job only writes the
    # document if the token it read when it started is still the current one.
    processing_token: Mapped[uuid.UUID | None] = mapped_column(default=uuid.uuid4)
    pii_findings: Mapped[dict[str, Any] | None]  # SPEC B7
    # D106: how well each page was read: {"counts": {...}, "ocr_pages": 2, "pages": [...]}
    extraction: Mapped[dict[str, Any] | None]
    # 9E E1: who the document is for: {"programmes": [...], "years": [...], "levels": [...]};
    # empty means everyone. Search never hides a document because of it, only ranks.
    applies_to: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # D84: for browsing only, never for ranking or hiding (services/documents/categories.py)
    # also for documents that don't come through the upload page (the demo's seed)
    category: Mapped[str] = mapped_column(
        String(20),
        default=lambda ctx: guess_category(ctx.get_current_parameters()["title"]),
        server_default=text("'other'"),
    )
    department: Mapped[str | None] = mapped_column(String(80))  # who issued it
    # D84: staff say "this changes a part of ..." (a whole replacement is a new version, B5)
    amends_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), index=True
    )
    pii_confirmed_at: Mapped[dt.datetime | None]
    pii_confirmed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    published_at: Mapped[dt.datetime | None]
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class Chunk(UUIDPk, WorkspaceScoped, CreatedAt, Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index"),  # makes ingestion re-runs idempotent
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv_gin", "tsv", postgresql_using="gin"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    # "Title · YYYY-MM-DD · Section" + content (SPEC C4); embedded and keyword-indexed.
    embed_text: Mapped[str] = mapped_column(Text)
    page: Mapped[int | None]
    section: Mapped[str | None] = mapped_column(String(300))
    token_count: Mapped[int]
    # Read by OCR from a scanned page (SPEC C6): answers may warn that the text can have errors.
    is_ocr: Mapped[bool] = mapped_column(server_default=text("false"))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIM))
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', embed_text)", persisted=True)
    )
