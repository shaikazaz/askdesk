"""Answers may be a fixed reply about personal records (9E E2): answer_type 'personal'
(the asker's own attendance, marks, fees) and 'refused' (someone else's)

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-17 20:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_messages_answer_type"
OLD = "('answer', 'not_found', 'verified', 'error', 'clarify')"
NEW = "('answer', 'not_found', 'verified', 'error', 'clarify', 'personal', 'refused')"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), "messages", type_="check")
    op.create_check_constraint(
        op.f(NAME), "messages", f"answer_type IS NULL OR answer_type IN {NEW}"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE messages SET answer_type = 'not_found' WHERE answer_type IN ('personal', 'refused')"
    )
    op.drop_constraint(op.f(NAME), "messages", type_="check")
    op.create_check_constraint(
        op.f(NAME), "messages", f"answer_type IS NULL OR answer_type IN {OLD}"
    )
