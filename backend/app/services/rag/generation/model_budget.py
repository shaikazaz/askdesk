"""9E E3: each cloud model's own daily budget, and models switched off for the day.

Groq's free tier counts requests per model and day, so every Groq model in GROQ_MODELS gets
its own counter (Redis, per India day). When a model has used GROQ_PER_MODEL_DAILY_CAP calls,
or answers "model not found / decommissioned" (it was retired), it is skipped for the rest of the
day and the chain moves to the next model at once, without calling it again. After "daily limit
reached" (429) it is skipped only as long as the provider asks (D91): Groq counts the last 24
hours, so one refusal at 01:15 must not leave the backup AI in charge until midnight. The
workspace and global caps (9C Q1-Q3) still count every LLM call on top.

Redis down: calls go through (the providers' own limits still apply); never block answers.
"""

import datetime as dt
import math
from collections.abc import Callable

from app.core.config import Settings
from app.core.logging import get_logger
from app.providers.base import LLMClient
from app.services.rag.generation.prompts import today_in_kolkata

log = get_logger(__name__)
LIMIT_PAUSE_SECONDS = 30 * 60  # after a daily limit when the provider names no time
TIME_UNKNOWN = ":time_unknown"  # the pause is our own guess, so readers are not told a time
KEEP_SECONDS = 2 * 24 * 3600  # counters outlive their day a little, then go


class ModelBudget:
    def __init__(
        self, redis, settings: Settings, *, today: Callable[[], dt.date] = today_in_kolkata
    ) -> None:
        self.redis = redis
        self.settings = settings
        self.today = today

    def cap_for(self, client: LLMClient) -> int:
        return self.settings.GROQ_PER_MODEL_DAILY_CAP if client.provider == "groq" else 0

    def _keys(self, client: LLMClient) -> tuple[str, str]:
        day = self.today().isoformat()
        name = f"{client.provider}:{client.model}:{day}"
        return f"llm-model-calls:{name}", f"llm-model-off:{name}"

    async def is_off(self, client: LLMClient) -> bool:
        return bool(await self.redis.exists(self._keys(client)[1]))

    async def why_off(self, client: LLMClient) -> tuple[str, float | None]:
        """(reason, seconds until it is asked again). The seconds are None unless the provider
        named them itself."""
        off = self._keys(client)[1]
        try:
            reason, left = await self.redis.get(off), await self.redis.ttl(off)
        except Exception as exc:
            log.warning("model_budget_unavailable", error=type(exc).__name__)
            return "unknown", None
        text = reason.decode() if isinstance(reason, bytes) else (reason or "unknown")
        if text == "daily_limit" and left > 0:
            return text, float(left)
        return text.removesuffix(TIME_UNKNOWN), None

    async def allow(self, client: LLMClient) -> bool:
        """Count one call; False if the model is off today or its budget is used up."""
        calls, _ = self._keys(client)
        try:
            if await self.is_off(client):
                return False
            cap = self.cap_for(client)
            if cap <= 0:
                return True
            used = await self.redis.incr(calls)
            if used == 1:
                await self.redis.expire(calls, KEEP_SECONDS)
            if used > cap:
                await self.redis.decr(calls)
                await self.switch_off(client, "budget_used")
                return False
            return True
        except Exception as exc:  # Redis down: never block an answer for a counter
            log.warning("model_budget_unavailable", error=type(exc).__name__)
            return True

    async def switch_off(self, client: LLMClient, reason: str, wait: float | None = None) -> None:
        """Skip this model for the rest of the India day; after the provider's own daily limit
        only for `wait` seconds (or LIMIT_PAUSE_SECONDS), then it is asked again."""
        _, off = self._keys(client)
        seconds = KEEP_SECONDS
        if reason == "daily_limit":
            seconds = min(KEEP_SECONDS, max(1, math.ceil(wait or LIMIT_PAUSE_SECONDS)))
        event = log.error if reason == "model_gone" else log.warning
        event(
            "llm_model_off_for_today",
            provider=client.provider,
            model=client.model,
            reason=reason,
            seconds=seconds,
        )
        try:
            guessed = reason == "daily_limit" and not wait
            await self.redis.set(off, reason + (TIME_UNKNOWN if guessed else ""), ex=seconds)
        except Exception as exc:
            log.warning("model_budget_unavailable", error=type(exc).__name__)
