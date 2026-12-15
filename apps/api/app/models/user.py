import datetime as dt
import uuid

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAt, Timestamps, UUIDPk, WorkspaceScoped, check_in

ROLES = ("member", "staff", "admin")
EMAIL_TOKEN_PURPOSES = ("verify_email", "reset_password")


class User(UUIDPk, WorkspaceScoped, Timestamps, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("workspace_id", "email"),
        CheckConstraint(check_in("role", ROLES), name="role"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    email: Mapped[str] = mapped_column(String(320))
    password_hash: Mapped[str | None] = mapped_column(String(255))  # NULL for guests
    role: Mapped[str] = mapped_column(String(10), server_default=text("'member'"))
    is_active: Mapped[bool] = mapped_column(server_default=text("false"))  # true after verify
    is_guest: Mapped[bool] = mapped_column(server_default=text("false"))  # SPEC A8
    email_verified_at: Mapped[dt.datetime | None]
    failed_login_count: Mapped[int] = mapped_column(server_default=text("0"))
    locked_until: Mapped[dt.datetime | None]
    last_login_at: Mapped[dt.datetime | None]
    # Bumped on password reset / logout-everywhere so old access tokens stop working.
    session_version: Mapped[int] = mapped_column(server_default=text("0"))


class RefreshToken(UUIDPk, WorkspaceScoped, CreatedAt, Base):
    """Only a hash of the token is stored. A family is one login; reuse revokes it (SPEC A3)."""

    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    family_id: Mapped[uuid.UUID] = mapped_column(index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[dt.datetime]
    revoked_at: Mapped[dt.datetime | None]
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("refresh_tokens.id", ondelete="SET NULL")
    )


class EmailToken(UUIDPk, WorkspaceScoped, CreatedAt, Base):
    """Single-use email verification and password-reset tokens, stored hashed (SPEC A2, A5)."""

    __tablename__ = "email_tokens"
    __table_args__ = (CheckConstraint(check_in("purpose", EMAIL_TOKEN_PURPOSES), name="purpose"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[dt.datetime]
    used_at: Mapped[dt.datetime | None]
