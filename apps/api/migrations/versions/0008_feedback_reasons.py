"""Feedback reasons (SPEC G1): reason codes, an optional note, updated_at for changed votes

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-17 02:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REASONS = "'wrong', 'outdated', 'not_my_question', 'incomplete', 'other'"


def upgrade() -> None:
    # No feedback API existed before this migration, so there are no rows to convert.
    op.execute("DELETE FROM feedback WHERE reason IS NOT NULL AND length(reason) > 20")
    op.alter_column(
        "feedback", "reason", type_=sa.String(20), existing_type=sa.Text(), existing_nullable=True
    )
    op.add_column("feedback", sa.Column("comment", sa.Text(), nullable=True))
    op.add_column(
        "feedback",
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_check_constraint(
        op.f("ck_feedback_reason"), "feedback", f"reason IS NULL OR reason IN ({REASONS})"
    )
    op.create_check_constraint(
        op.f("ck_feedback_reason_only_down"),
        "feedback",
        "rating = 'down' OR (reason IS NULL AND comment IS NULL)",
    )
    op.create_index(
        "ix_feedback_workspace_id_updated_at", "feedback", ["workspace_id", "updated_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_feedback_workspace_id_updated_at", table_name="feedback")
    op.drop_constraint(op.f("ck_feedback_reason_only_down"), "feedback", type_="check")
    op.drop_constraint(op.f("ck_feedback_reason"), "feedback", type_="check")
    op.drop_column("feedback", "updated_at")
    op.drop_column("feedback", "comment")
    op.alter_column(
        "feedback", "reason", type_=sa.Text(), existing_type=sa.String(20), existing_nullable=True
    )
