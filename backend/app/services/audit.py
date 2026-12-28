"""Audit log (SPEC A9): who did what, and when. Rows are only ever added, never edited.

The entry is added to the caller's transaction, so it is saved only if the action itself
is saved (no log line for an action that was rolled back, and no action without one).
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import utcnow
from app.models import AuditLog

# SPEC A9. Later prompts add the endpoints that write the other actions.
AUDIT_ACTIONS = (
    "publish",
    "replace",
    "unpublish",
    "delete",
    "approve",
    "role_change",
    "data_deletion",
    # Verified answers (SPEC F2)
    "propose",
    "reject",
    "edit",
    "archive",
    "knowledge_gap",
    "feature_flag",  # SPEC F3: verified matching on/off per workspace
    # Search (SPEC D8, D9)
    "glossary_add",
    "glossary_edit",
    "glossary_delete",
    "amends_changed",  # D84: "this changes a part of ..."
    "reprocess_published",
    "reprocess_published_result",  # 9C2 DO11
    "workspace_settings_changed",  # 9E E1: name and programme lists
    # Login security (SPEC A10-A15)
    "password_change",
    "session_revoked",
    "sessions_revoked_others",
    "2fa_enabled",
    "2fa_disabled",
    "2fa_reset",
    "backup_codes_regenerated",
    "backup_code_used",
    "reauth",
    # Privacy (SPEC I4)
    "retention_run",
)


def record(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    action: str,
    target_type: str,
    target_id: uuid.UUID | None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    if action not in AUDIT_ACTIONS:
        raise ValueError(f"unknown audit action: {action!r}")
    entry = AuditLog(
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details or {},
        # The real clock, not now() (the transaction start): two actions in one
        # transaction (replace, then publish) keep their order.
        created_at=utcnow(),
    )
    session.add(entry)
    return entry
