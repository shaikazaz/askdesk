"""Escalations (SPEC F1): in_progress status, sources tried, student note, who took it

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-16 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EMPTY_LIST = sa.text("'[]'::jsonb")


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("sources_tried", postgresql.JSONB(), server_default=EMPTY_LIST, nullable=False),
    )
    op.drop_constraint(op.f("ck_escalations_status"), "escalations", type_="check")
    # "closed" was never used by any endpoint; such a row would be an answered one.
    op.execute("UPDATE escalations SET status = 'answered' WHERE status = 'closed'")
    op.alter_column("escalations", "status", type_=sa.String(15), existing_type=sa.String(10))
    op.create_check_constraint(
        op.f("ck_escalations_status"),
        "escalations",
        "status IN ('open', 'in_progress', 'answered')",
    )
    op.add_column("escalations", sa.Column("note", sa.Text(), nullable=True))
    op.add_column(
        "escalations",
        sa.Column("sources_tried", postgresql.JSONB(), server_default=EMPTY_LIST, nullable=False),
    )
    op.add_column("escalations", sa.Column("taken_by", sa.UUID(), nullable=True))
    op.add_column("escalations", sa.Column("taken_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        op.f("fk_escalations_taken_by_users"),
        "escalations",
        "users",
        ["taken_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_escalations_user_id_created_at"), "escalations", ["user_id", "created_at"]
    )
    op.create_index(
        op.f("uq_escalations_message_id"),
        "escalations",
        ["message_id"],
        unique=True,
        postgresql_where=sa.text("message_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_escalations_message_id", table_name="escalations")
    op.drop_index("ix_escalations_user_id_created_at", table_name="escalations")
    op.drop_constraint(op.f("fk_escalations_taken_by_users"), "escalations", type_="foreignkey")
    op.drop_column("escalations", "taken_at")
    op.drop_column("escalations", "taken_by")
    op.drop_column("escalations", "sources_tried")
    op.drop_column("escalations", "note")
    op.drop_constraint(op.f("ck_escalations_status"), "escalations", type_="check")
    op.execute("UPDATE escalations SET status = 'open' WHERE status = 'in_progress'")
    op.alter_column("escalations", "status", type_=sa.String(10), existing_type=sa.String(15))
    op.create_check_constraint(
        op.f("ck_escalations_status"), "escalations", "status IN ('open', 'answered', 'closed')"
    )
    op.drop_column("messages", "sources_tried")
