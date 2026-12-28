"""users.profile (programme, year, level) and documents.applies_to (9E E1)

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-17 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A constant default: Postgres adds these without rewriting the tables.
    op.add_column(
        "users",
        sa.Column("profile", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
    )
    op.add_column(
        "documents",
        sa.Column("applies_to", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("documents", "applies_to")
    op.drop_column("users", "profile")
