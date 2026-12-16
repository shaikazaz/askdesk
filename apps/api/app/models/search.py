import uuid

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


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
