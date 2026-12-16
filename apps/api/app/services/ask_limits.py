"""Question limits (SPEC E5). Days are counted from midnight Asia/Kolkata.

- Logged-in users (members, staff, admins): MEMBER_ASK_PER_MINUTE and MEMBER_ASK_PER_DAY
  per account.
- Guests: GUEST_ASK_PER_MINUTE and GUEST_ASK_PER_DAY per IP address (guest accounts are
  free to create, so counting per account would not limit anything).
- Workspace: DAILY_REQUEST_CAP questions per day may use the LLM. After that the workspace
  is in verified-answers-only mode until midnight: no LLM call, approved verified answers
  are still served. This keeps the free provider quotas from running out.
"""

import uuid

from redis.asyncio import Redis

from app.core import ratelimit
from app.core.config import Settings

WORKSPACE_LLM_COUNTER = "ws-llm"


async def check_ask_limits(redis: Redis, settings: Settings, *, user, ip: str) -> None:
    """Raise 429 if this question is over a limit (it is counted either way)."""
    if user.is_guest:
        await ratelimit.hit(redis, "ask-guest-min", ip, settings.GUEST_ASK_PER_MINUTE, 60)
        await ratelimit.hit_daily(redis, "ask-guest-day", ip, settings.GUEST_ASK_PER_DAY)
    else:
        account = str(user.id)
        await ratelimit.hit(redis, "ask-user-min", account, settings.MEMBER_ASK_PER_MINUTE, 60)
        await ratelimit.hit_daily(redis, "ask-user-day", account, settings.MEMBER_ASK_PER_DAY)


class WorkspaceQuota:
    """Today's LLM questions of one workspace (SPEC E5 daily cap)."""

    def __init__(self, redis: Redis, workspace_id: uuid.UUID, cap: int) -> None:
        self.redis = redis
        self.ident = str(workspace_id)
        self.cap = cap

    async def used(self) -> int:
        return await ratelimit.daily_count(self.redis, WORKSPACE_LLM_COUNTER, self.ident)

    async def reached(self) -> bool:
        return await self.used() >= self.cap

    async def consume(self) -> None:
        await ratelimit.add_daily(self.redis, WORKSPACE_LLM_COUNTER, self.ident)
