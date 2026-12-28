import uuid

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, Timestamps, UUIDPk, WorkspaceScoped


class SearchTerm(Base):
    """One word of a workspace's published, visible-to-everyone chunks (SPEC D7): the
    vocabulary that misspelled question words are corrected against. Rebuilt by
    services.vocabulary.refresh_vocabulary whenever that set of documents changes."""

    __tablename__ = "search_terms"
    __table_args__ = (
        Index(
            "ix_search_terms_term_trgm",
            "term",
            postgresql_using="gin",
            postgresql_ops={"term": "gin_trgm_ops"},
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    term: Mapped[str] = mapped_column(String(40), primary_key=True)
    frequency: Mapped[int]


class GlossaryTerm(UUIDPk, WorkspaceScoped, Timestamps, Base):
    """A staff-editable abbreviation or local word and what it means (SPEC D8), e.g.
    "OD" = "on-duty". Questions that use the term are also searched with its meaning."""

    __tablename__ = "glossary_terms"
    __table_args__ = (UniqueConstraint("workspace_id", "term_key"),)

    term: Mapped[str] = mapped_column(String(40))  # as staff typed it: "OD", "mid-sem"
    term_key: Mapped[str] = mapped_column(String(40))  # lower case, for uniqueness
    expansion: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
