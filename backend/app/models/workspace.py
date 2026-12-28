from typing import Any

from sqlalchemy import CheckConstraint, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, Timestamps, UUIDPk, WorkspaceScoped


class Workspace(UUIDPk, Timestamps, Base):
    __tablename__ = "workspaces"
    __table_args__ = (CheckConstraint("slug ~ '^[a-z0-9][a-z0-9-]{1,39}$'", name="slug_format"),)

    slug: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    # Signup email domain (SPEC A2). NULL for the public demo workspace.
    email_domain: Mapped[str | None] = mapped_column(String(253))
    is_demo: Mapped[bool] = mapped_column(server_default=text("false"))
    # Per-workspace options, e.g. {"roll_number_pattern": "..."} (SPEC B7).
    settings: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class FeatureFlag(UUIDPk, WorkspaceScoped, Timestamps, Base):
    __tablename__ = "feature_flags"
    __table_args__ = (UniqueConstraint("workspace_id", "key"),)

    key: Mapped[str] = mapped_column(String(50))
    enabled: Mapped[bool] = mapped_column(server_default=text("false"))
