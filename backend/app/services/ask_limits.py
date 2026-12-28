"""Question limits (SPEC E5). Days are counted from midnight Asia/Kolkata.

- Logged-in users (members, staff, admins): MEMBER_ASK_PER_MINUTE and MEMBER_ASK_PER_DAY
  per account (0 a day = no daily limit, the default since D82).
- Guests: GUEST_ASK_PER_MINUTE and GUEST_ASK_PER_DAY per IP address (guest accounts are
  free to create, so counting per account would not limit anything).
- Workspace: DAILY_REQUEST_CAP LLM calls per day (DEMO_DAILY_CAP for the public demo), and
  LLM_GLOBAL_DAILY_CAP for all workspaces together (one shared Groq key). After that the
  workspace is in verified-answers-only mode until midnight: no LLM call, approved verified
  answers are still served. This keeps the free provider quotas from running out.
"""

import uuid

from redis.asyncio import Redis

from app.core import ratelimit
from app.core.config import Settings

WORKSPACE_LLM_COUNTER = "ws-llm"
GLOBAL_LLM_COUNTER = "llm-all"
GLOBAL_IDENT = "all"


async def check_ask_limits(redis: Redis, settings: Settings, *, user, ip: str) -> int | None:
    """Raise 429 if this question is over a limit (it is counted either way). Returns how
    many questions the user has left today (None: guests, or no daily limit), for the chat."""
    if user.is_guest:
        await ratelimit.hit(redis, "ask-guest-min", ip, settings.GUEST_ASK_PER_MINUTE, 60)
        await ratelimit.hit_daily(redis, "ask-guest-day", ip, settings.GUEST_ASK_PER_DAY)
        return None
    account = str(user.id)
    await ratelimit.hit(redis, "ask-user-min", account, settings.MEMBER_ASK_PER_MINUTE, 60)
    if settings.MEMBER_ASK_PER_DAY == 0:
        return None
    await ratelimit.hit_daily(redis, "ask-user-day", account, settings.MEMBER_ASK_PER_DAY)
    used = await ratelimit.daily_count(redis, "ask-user-day", account)
    return max(0, settings.MEMBER_ASK_PER_DAY - used)


class WorkspaceQuota:
    """Today's LLM calls of one workspace AND of the whole server (SPEC E5, 9C Q1-Q3).

    Every LLM call counts (the follow-up rewrite, the search rewrite and the answer), not
    one per question. All workspaces share one Groq key, so there is also one global
    counter (LLM_GLOBAL_DAILY_CAP). A call is allowed only if BOTH counters stay within
    their caps after an atomic INCR; otherwise the INCR is undone and the caller switches to
    verified-answers-only mode. INCR-then-compare means two requests at once can't both
    take the last call."""

    def __init__(
        self, redis: Redis, workspace_id: uuid.UUID, cap: int, global_cap: int | None = None
    ) -> None:
        self.redis = redis
        self.ident = str(workspace_id)
        self.cap = cap
        self.global_cap = global_cap

    @classmethod
    def for_workspace(cls, redis: Redis, settings: Settings, workspace) -> "WorkspaceQuota":
        cap = settings.DEMO_DAILY_CAP if workspace.is_demo else settings.DAILY_REQUEST_CAP
        return cls(redis, workspace.id, cap, settings.LLM_GLOBAL_DAILY_CAP)

    async def used(self) -> int:
        return await ratelimit.daily_count(self.redis, WORKSPACE_LLM_COUNTER, self.ident)

    async def global_used(self) -> int:
        return await ratelimit.daily_count(self.redis, GLOBAL_LLM_COUNTER, GLOBAL_IDENT)

    async def reached(self) -> bool:
        if await self.used() >= self.cap:
            return True
        return self.global_cap is not None and await self.global_used() >= self.global_cap

    async def try_consume(self) -> bool:
        """Count one LLM call if both caps allow it. False = cap reached, nothing counted."""
        mine = await ratelimit.add_daily(self.redis, WORKSPACE_LLM_COUNTER, self.ident)
        total = None
        if self.global_cap is not None:
            total = await ratelimit.add_daily(self.redis, GLOBAL_LLM_COUNTER, GLOBAL_IDENT)
        if mine > self.cap or (total is not None and total > self.global_cap):
            await ratelimit.undo_daily(self.redis, WORKSPACE_LLM_COUNTER, self.ident)
            if total is not None:
                await ratelimit.undo_daily(self.redis, GLOBAL_LLM_COUNTER, GLOBAL_IDENT)
            return False
        return True

    async def consume(self) -> None:
        await self.try_consume()
