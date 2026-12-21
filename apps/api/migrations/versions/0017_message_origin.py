"""messages.origin: "preview" (a staff draft preview) or "reask" ("Not my question"); such
questions and answers are left out of the Insights numbers (9G TR7)

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-21 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("origin", sa.String(10), nullable=True))
    op.create_check_constraint(
        "ck_messages_origin", "messages", "origin IS NULL OR origin IN ('preview', 'reask')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_messages_origin", "messages", type_="check")
    op.drop_column("messages", "origin")
