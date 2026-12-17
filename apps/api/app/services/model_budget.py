"""9E E3: each cloud model's own daily budget, and models switched off for the day.

Groq's free tier counts requests per model and day, so every Groq model in GROQ_MODELS gets
its own counter (Redis, per India day). When a model has used GROQ_PER_MODEL_DAILY_CAP calls,
or answers "daily limit reached" (429) or "model not found / decommissioned" (it was retired),
it is skipped for the rest of the day and the chain moves to the next model at once, without
calling it again. The workspace and global caps (9C Q1-Q3) still count every LLM call on top.

Redis down: calls go through (the providers' own limits still apply); never block answers.
"""

import datetime as dt
from collections.abc import Callable

from app.core.config import Settings
from app.core.logging import get_logger
from app.providers.base import LLMClient
from app.services.prompts import today_in_kolkata

log = get_logger(__name__)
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

    async def switch_off(self, client: LLMClient, reason: str) -> None:
        """Skip this model for the rest of the India day."""
        _, off = self._keys(client)
        event = log.error if reason == "model_gone" else log.warning
        event(
            "llm_model_off_for_today", provider=client.provider, model=client.model, reason=reason
        )
        try:
            await self.redis.set(off, reason, ex=KEEP_SECONDS)
        except Exception as exc:
            log.warning("model_budget_unavailable", error=type(exc).__name__)
