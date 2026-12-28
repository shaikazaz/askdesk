"""Answers may be a clarifying question (SPEC D12): answer_type 'clarify'

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-16 23:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_messages_answer_type"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), "messages", type_="check")
    op.create_check_constraint(
        op.f(NAME),
        "messages",
        "answer_type IS NULL OR "
        "answer_type IN ('answer', 'not_found', 'verified', 'error', 'clarify')",
    )


def downgrade() -> None:
    op.execute("UPDATE messages SET answer_type = 'not_found' WHERE answer_type = 'clarify'")
    op.drop_constraint(op.f(NAME), "messages", type_="check")
    op.create_check_constraint(
        op.f(NAME),
        "messages",
        "answer_type IS NULL OR answer_type IN ('answer', 'not_found', 'verified', 'error')",
    )
