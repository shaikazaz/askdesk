"""Per-workspace feature flags (feature_flags table). A missing row means the default."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FeatureFlag

VERIFIED_MATCHING = "verified_matching"  # SPEC F3: verified answers before normal search

# key -> (default, what it does)
FLAGS: dict[str, tuple[bool, str]] = {
    VERIFIED_MATCHING: (
        True,
        "Serve an approved verified answer before normal search when a question is "
        "near-identical to its question.",
    ),
}


async def is_enabled(session: AsyncSession, workspace_id: uuid.UUID, key: str) -> bool:
    default = FLAGS[key][0]
    value = await session.scalar(
        select(FeatureFlag.enabled).where(
            FeatureFlag.workspace_id == workspace_id, FeatureFlag.key == key
        )
    )
    return default if value is None else bool(value)


async def all_flags(session: AsyncSession, workspace_id: uuid.UUID) -> dict[str, bool]:
    rows = await session.execute(
        select(FeatureFlag.key, FeatureFlag.enabled).where(FeatureFlag.workspace_id == workspace_id)
    )
    stored = {k: v for k, v in rows.all()}
    return {key: stored.get(key, default) for key, (default, _) in FLAGS.items()}
