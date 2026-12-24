"""One AI call that must return JSON of a given schema.

The reply is parsed and validated here. A reply that does not fit is sent back once with the
error; a second bad one raises AIFailed, and the caller goes on without this engine. Calls and
tokens are counted against the daily limits and the limits of one question."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError

from app.core.logging import get_logger
from app.providers.base import ChatMessage, LLMResult
from app.providers.chain import AllProvidersFailed, DataScope, LLMChain
from app.providers.openai_compat import estimate_tokens
from app.services.ai_rag.schemas import short_schema

log = get_logger("app.services.ai_rag")


MAX_WAITS = 3  # for a free limit per minute: one question makes several calls
_sleep = asyncio.sleep


class AIFailed(RuntimeError):
    """This engine can't answer now (no provider, a limit, no valid reply): `reason`."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Budget:
    """The limits of one question."""

    max_calls: int
    max_seconds: float
    started: float = field(default_factory=time.perf_counter)
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    log: list[dict] = field(default_factory=list)
    last: LLMResult | None = None
    waits: int = 0

    def may_wait(self, seconds: float | None) -> bool:
        """The provider is only busy, and the question still has the time to wait for it."""
        used = time.perf_counter() - self.started
        return bool(seconds) and self.waits < MAX_WAITS and used + seconds < self.max_seconds

    def room_for(self, calls: int) -> bool:
        used = time.perf_counter() - self.started
        return self.calls + calls <= self.max_calls and used < self.max_seconds


def json_text(reply: str) -> str:
    """The JSON object of a reply that may have a code fence or words around it."""
    start, end = reply.find("{"), reply.rfind("}")
    return reply[start : end + 1] if 0 <= start < end else reply


def _problems(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'reply'}: {e['msg']}" for e in exc.errors()[:5]
        )
    return "the reply is not valid JSON"


async def ask_json[T: BaseModel](
    step: str,
    messages: list[ChatMessage],
    schema: type[T],
    *,
    chain: LLMChain,
    scope: DataScope,
    budget: Budget,
    allow: Callable[[], Awaitable[bool]],
    max_tokens: int,
    reasoning_effort: str = "",
) -> T:
    asked = messages
    options = {
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "json_schema": {"name": schema.__name__.lower(), "schema": short_schema(schema)},
    }
    if reasoning_effort:
        options["reasoning_effort"] = reasoning_effort
    for attempt in range(2):
        if budget.calls >= budget.max_calls:
            raise AIFailed("too_many_calls")
        if not await allow():
            raise AIFailed("daily_cap")
        budget.calls += 1
        started = time.perf_counter()
        while True:
            try:
                result = await chain.complete(asked, scope=scope, **options)
                break
            except AllProvidersFailed as exc:
                if not budget.may_wait(exc.wait):
                    log.warning("ai_rag_no_provider", step=step)
                    raise AIFailed("no_provider") from exc
                budget.waits += 1
                log.info("ai_rag_waits_for_limit", step=step, seconds=round(exc.wait or 0))
                await _sleep((exc.wait or 0) + 0.5)
        budget.last = result
        budget.prompt_tokens += result.prompt_tokens or estimate_tokens(asked)
        budget.completion_tokens += result.completion_tokens or 0
        entry = {
            "step": step,
            "provider": result.provider,
            "model": result.model,
            "ms": int((time.perf_counter() - started) * 1000),
            "ok": True,
        }
        budget.log.append(entry)
        try:
            return schema.model_validate(json.loads(json_text(result.text)))
        except (ValueError, ValidationError) as exc:
            entry["ok"] = False
            problem = _problems(exc)
            # the kind of problem only: the reply may repeat document text
            log.warning("ai_rag_bad_reply", step=step, attempt=attempt + 1)
            asked = [
                *messages,
                {"role": "assistant", "content": result.text[:4000]},
                {
                    "role": "user",
                    "content": f"That reply does not fit the schema ({problem}). "
                    "Reply again with the corrected JSON object only.",
                },
            ]
    raise AIFailed(f"bad_reply_{step}")
