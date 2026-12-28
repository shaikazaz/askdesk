import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, CreatedAt, UUIDPk, WorkspaceScoped


class AuditLog(UUIDPk, WorkspaceScoped, CreatedAt, Base):
    """Who did what (SPEC A9).

    Actions: publish, replace, unpublish, delete, approve, role change, data deletion.
    """

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_workspace_id_created_at", "workspace_id", "created_at"),)

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(50))
    target_type: Mapped[str] = mapped_column(String(50))
    target_id: Mapped[uuid.UUID | None]
    details: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
