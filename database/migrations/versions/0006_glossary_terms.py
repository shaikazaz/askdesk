"""Glossary (SPEC D8): staff-editable abbreviations per workspace

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16 22:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "glossary_terms",
        sa.Column("term", sa.String(40), nullable=False),
        sa.Column("term_key", sa.String(40), nullable=False),
        sa.Column("expansion", sa.String(200), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_glossary_terms_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_glossary_terms_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_glossary_terms")),
        sa.UniqueConstraint(
            "workspace_id", "term_key", name=op.f("uq_glossary_terms_workspace_id_term_key")
        ),
    )
    op.create_index(
        op.f("ix_glossary_terms_workspace_id"), "glossary_terms", ["workspace_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_glossary_terms_workspace_id"), table_name="glossary_terms")
    op.drop_table("glossary_terms")
