"""The one permission filter for every retrieval path (SPEC D1, B3, B6; CLAUDE.md rule 3).

Search, answers and source viewers must select documents and chunks through
`document_filter` or `visible_chunks`, never with their own WHERE clauses.

- Members and guests: published documents with visibility "everyone" only.
- Staff and admins: published documents of any visibility; with preview_drafts=True also
  drafts (SPEC B6). The flag is ignored for members and guests: it can never widen their view.
- Nobody sees processing, failed, replaced or unpublished documents, or another workspace.
- Draft preview never includes a draft with personal data nobody has confirmed (SPEC B7,
  9C P4): its chunks would go to the LLM before a person checked them.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import ColumnElement, Select, and_, func, or_, select

from app.models import Chunk, Document

STAFF_ROLES = ("staff", "admin")


@dataclass(frozen=True)
class Viewer:
    workspace_id: uuid.UUID
    role: str
    is_guest: bool = False

    @property
    def is_staff(self) -> bool:
        return self.role in STAFF_ROLES and not self.is_guest

    @classmethod
    def of(cls, current) -> "Viewer":
        """From the API's CurrentUser."""
        return cls(
            workspace_id=current.workspace_id, role=current.role, is_guest=current.user.is_guest
        )


def document_filter(viewer: Viewer, *, preview_drafts: bool = False) -> ColumnElement[bool]:
    clauses = [Document.workspace_id == viewer.workspace_id]
    if viewer.is_staff:
        if preview_drafts:
            # JSON null and SQL NULL both mean "no findings" (old rows hold JSON null).
            no_unconfirmed_pii = or_(
                Document.pii_findings.is_(None),
                func.jsonb_typeof(Document.pii_findings) == "null",
                Document.pii_confirmed_at.is_not(None),
            )
            clauses.append(
                or_(
                    Document.status == "published",
                    and_(Document.status == "draft", no_unconfirmed_pii),
                )
            )
        else:
            clauses.append(Document.status == "published")
    else:
        clauses.append(Document.status == "published")
        clauses.append(Document.visibility == "everyone")
    return and_(*clauses)


def visible_chunks(viewer: Viewer, *, preview_drafts: bool = False) -> Select[tuple[Chunk]]:
    """SELECT of the chunks this viewer may read. Callers add ordering and limits."""
    return (
        select(Chunk)
        .join(Document, Document.id == Chunk.document_id)
        .where(
            Chunk.workspace_id == viewer.workspace_id,
            document_filter(viewer, preview_drafts=preview_drafts),
        )
    )
