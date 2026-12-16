"""Verified answers (SPEC F2): revisions in a group, rejection details

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16 19:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "verified_answers"


def upgrade() -> None:
    op.add_column(T, sa.Column("group_id", sa.UUID(), nullable=True))
    op.execute("UPDATE verified_answers SET group_id = id")  # each old row: its own group
    op.alter_column(T, "group_id", nullable=False)
    op.add_column(
        T, sa.Column("revision", sa.Integer(), server_default=sa.text("1"), nullable=False)
    )
    op.add_column(T, sa.Column("rejected_by", sa.UUID(), nullable=True))
    op.add_column(T, sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(T, sa.Column("reject_reason", sa.Text(), nullable=True))
    op.create_foreign_key(
        op.f("fk_verified_answers_rejected_by_users"),
        T,
        "users",
        ["rejected_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_verified_answers_group_id"), T, ["group_id"])
    op.create_index(
        op.f("uq_verified_answers_group_id_approved"),
        T,
        ["group_id"],
        unique=True,
        postgresql_where=sa.text("status = 'approved'"),
    )
    op.create_index(
        op.f("uq_verified_answers_group_id_proposed"),
        T,
        ["group_id"],
        unique=True,
        postgresql_where=sa.text("status = 'proposed' AND NOT is_knowledge_gap"),
    )


def downgrade() -> None:
    op.drop_index(op.f("uq_verified_answers_group_id_proposed"), table_name=T)
    op.drop_index(op.f("uq_verified_answers_group_id_approved"), table_name=T)
    op.drop_index(op.f("ix_verified_answers_group_id"), table_name=T)
    op.drop_constraint(op.f("fk_verified_answers_rejected_by_users"), T, type_="foreignkey")
    op.drop_column(T, "reject_reason")
    op.drop_column(T, "rejected_at")
    op.drop_column(T, "rejected_by")
    op.drop_column(T, "revision")
    op.drop_column(T, "group_id")
