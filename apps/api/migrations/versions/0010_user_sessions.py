"""Signed-in devices (SPEC A11-A13): one row per refresh-token family

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-17 08:00:00

Families that are still active get a row, so nobody is logged out by the upgrade (their
next refresh finds the row; browser and OS show as unknown until the next login).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("device_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "browser",
            sa.String(length=40),
            server_default=sa.text("'Unknown browser'"),
            nullable=False,
        ),
        sa.Column(
            "os", sa.String(length=40), server_default=sa.text("'Unknown OS'"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "last_active_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=20), nullable=True),
        sa.Column("reauth_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_user_sessions_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
    )
    op.create_index(op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"], unique=False)
    op.create_index(
        op.f("ix_user_sessions_workspace_id"), "user_sessions", ["workspace_id"], unique=False
    )
    op.create_index(
        "ix_user_sessions_user_id_device_hash",
        "user_sessions",
        ["user_id", "device_hash"],
        unique=False,
    )
    op.execute(
        """
        INSERT INTO user_sessions
            (id, workspace_id, user_id, created_at, last_active_at, expires_at)
        SELECT r.family_id, r.workspace_id, r.user_id, f.first_seen, r.created_at, r.expires_at
        FROM refresh_tokens r
        JOIN (
            SELECT family_id, min(created_at) AS first_seen
            FROM refresh_tokens GROUP BY family_id
        ) f ON f.family_id = r.family_id
        WHERE r.revoked_at IS NULL AND r.expires_at > now()
        ON CONFLICT (id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_index("ix_user_sessions_user_id_device_hash", table_name="user_sessions")
    op.drop_index(op.f("ix_user_sessions_workspace_id"), table_name="user_sessions")
    op.drop_index(op.f("ix_user_sessions_user_id"), table_name="user_sessions")
    op.drop_table("user_sessions")
