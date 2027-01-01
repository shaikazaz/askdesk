"""Mask personal data in verified-answer questions and drop question text from audit rows
(SPEC I4, 9C P2 + P3). Data only: no schema change.

- verified_answers.question: other students see it ("Verified answer to: ..."), so phone
  numbers, emails and the workspace's roll numbers are masked like the B7 warning.
- audit_log.details.question: replaced by question_len (the audit log is kept 365 days).

The downgrade does nothing: masked values can't be unmasked (that is the point).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-17 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.services.rag.preprocessing.pii import compile_roll_pattern, mask_personal_data

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    patterns = {
        ws_id: compile_roll_pattern((settings or {}).get("roll_number_pattern"))
        for ws_id, settings in bind.execute(sa.text("SELECT id, settings FROM workspaces"))
    }
    rows = bind.execute(sa.text("SELECT id, workspace_id, question FROM verified_answers"))
    for answer_id, ws_id, question in list(rows):
        masked = mask_personal_data(question, patterns.get(ws_id))
        if masked != question:
            bind.execute(
                sa.text("UPDATE verified_answers SET question = :q WHERE id = :id"),
                {"q": masked, "id": answer_id},
            )
    bind.execute(
        sa.text(
            "UPDATE audit_logs SET details = (details - 'question') || jsonb_build_object("
            "'question_len', length(details->>'question')) WHERE details ? 'question'"
        )
    )


def downgrade() -> None:
    pass
