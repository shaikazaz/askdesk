"""documents: category, department, and which document it changes a part of (D84)

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-23 17:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.services.documents.categories import guess_category
from app.services.documents.profiles import applies_of, for_everyone_is_empty, options_of

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("category", sa.String(20), server_default=sa.text("'other'"), nullable=False),
    )
    op.add_column("documents", sa.Column("department", sa.String(80), nullable=True))
    op.add_column("documents", sa.Column("amends_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_documents_amends_id_documents"),
        "documents",
        "documents",
        ["amends_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_documents_amends_id"), "documents", ["amends_id"])
    # The documents already here get the category their title says (staff can change it).
    db = op.get_bind()
    documents = sa.table(
        "documents", sa.column("id", sa.Uuid()), sa.column("title"), sa.column("category")
    )
    for doc_id, title in db.execute(sa.select(documents.c.id, documents.c.title)).all():
        db.execute(
            documents.update()
            .where(documents.c.id == doc_id)
            .values(category=guess_category(title))
        )
    _all_branches_is_everyone(db)


def _all_branches_is_everyone(db) -> None:
    """A document with every programme, year and level ticked is for everyone: stored as
    empty from now on (profiles.for_everyone_is_empty)."""
    ws = sa.table("workspaces", sa.column("id", sa.Uuid()), sa.column("settings", JSONB()))
    docs = sa.table(
        "documents",
        sa.column("id", sa.Uuid()),
        sa.column("workspace_id", sa.Uuid()),
        sa.column("applies_to", JSONB()),
    )
    options = {i: options_of(s) for i, s in db.execute(sa.select(ws.c.id, ws.c.settings)).all()}
    rows = db.execute(sa.select(docs.c.id, docs.c.workspace_id, docs.c.applies_to)).all()
    for doc_id, workspace_id, raw in rows:
        before = applies_of(raw)
        after = for_everyone_is_empty(before, options[workspace_id])
        if after != before:
            db.execute(docs.update().where(docs.c.id == doc_id).values(applies_to=after.as_dict()))


def downgrade() -> None:
    op.drop_index(op.f("ix_documents_amends_id"), table_name="documents")
    op.drop_constraint(op.f("fk_documents_amends_id_documents"), "documents", type_="foreignkey")
    op.drop_column("documents", "amends_id")
    op.drop_column("documents", "department")
    op.drop_column("documents", "category")
