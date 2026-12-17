"""documents.processing_token: the current ingest job's token (9C2 DO9)

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-17 19:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable, no default: adding it does not rewrite the table. Old rows have NULL, which
    # still matches a job that read NULL; every new (re)process sets a fresh token.
    op.add_column("documents", sa.Column("processing_token", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.drop_column("documents", "processing_token")
