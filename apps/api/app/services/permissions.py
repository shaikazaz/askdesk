"""The one permission filter for every retrieval path (SPEC D1, B3, B6; CLAUDE.md rule 3).

Search, answers and source viewers must select documents and chunks through
`document_filter` or `visible_chunks`, never with their own WHERE clauses.

- Members and guests: published documents with visibility "everyone" only.
- Staff and admins: published documents of any visibility; with preview_drafts=True also
  drafts (SPEC B6). The flag is ignored for members and guests: it can never widen their view.
- Nobody sees processing, failed, replaced or unpublished documents, or another workspace.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import ColumnElement, Select, and_, select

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
        statuses = ["published", "draft"] if preview_drafts else ["published"]
        clauses.append(Document.status.in_(statuses))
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
