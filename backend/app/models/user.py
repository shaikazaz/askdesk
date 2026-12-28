import datetime as dt
import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, CreatedAt, Timestamps, UUIDPk, WorkspaceScoped, check_in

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
    # TOTP 2FA (SPEC A10): Fernet-encrypted secrets, never stored in clear text. The pending
    # one is shown during setup and becomes the real one when the first code matches.
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)
    totp_pending_enc: Mapped[str | None] = mapped_column(Text)
    totp_enabled_at: Mapped[dt.datetime | None]
    # The last 30-second step whose code was accepted: a code can't be used twice.
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    # 9E E1: {"programme": "ECE", "year": 2, "level": "UG", "asked": true}, all optional
    profile: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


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


class UserSession(WorkspaceScoped, Base):
    """One signed-in device (SPEC A11-A13). The id IS the refresh-token family id: one login
    = one family = one row. Every request checks that its row is not revoked, so "log out
    this device" works at once, not after the 15-minute access token runs out."""

    __tablename__ = "user_sessions"
    __table_args__ = (Index("ix_user_sessions_user_id_device_hash", "user_id", "device_hash"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # SHA-256 of the long-lived device id cookie; the cookie value itself is never stored.
    device_hash: Mapped[str | None] = mapped_column(String(64))
    browser: Mapped[str] = mapped_column(String(40), server_default=text("'Unknown browser'"))
    os: Mapped[str] = mapped_column(String(40), server_default=text("'Unknown OS'"))
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())  # first seen
    last_active_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[dt.datetime]
    revoked_at: Mapped[dt.datetime | None]
    revoked_reason: Mapped[str | None] = mapped_column(String(20))
    # When the password (and 2FA code) was last entered on this device (SPEC A14).
    reauth_at: Mapped[dt.datetime | None]


class BackupCode(UUIDPk, WorkspaceScoped, CreatedAt, Base):
    """Single-use 2FA backup codes (SPEC A10), stored as Argon2id hashes; shown once."""

    __tablename__ = "backup_codes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[str] = mapped_column(String(255))
    used_at: Mapped[dt.datetime | None]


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
