"""The LLM provider chain: privacy rule, retries and fallback (SPEC E1, E6; DECISIONS D4).

PRIVACY RULE (enforced here, in code, not only by config): Gemini may only ever see data
of the public demo workspace (workspaces.is_demo = true). For every other workspace it is
removed from the chain, even when LLM_PROVIDERS lists it, and even when every other
provider has failed. Two independent checks:
  1. clients_for() leaves public-demo-only clients out for a private workspace;
  2. _guard() runs right before each call and raises PrivacyRuleViolation (never retried,
     never turned into a fallback) if a public-demo-only client is about to be used.

Order of work for one request: provider 1 (1 + LLM_RETRIES tries, with backoff) ->
provider 2 -> ... -> AllProvidersFailed. When the free limit per minute is used up, the next
cloud model is tried at once; when only the slow local model is left, the chain waits as long
as the provider asks (LLM_BUSY_MAX_WAIT_SECONDS): that is faster than the local model, and its
answers are much better (D86). A stream that fails after it has sent text is
not retried (the reader has already seen part of an answer): StreamBroken.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.core.config import Settings
from app.core.logging import get_logger
from app.providers.base import (
    ChatMessage,
    LLMBusy,
    LLMClient,
    LLMCut,
    LLMError,
    LLMNoRetry,
    LLMResult,
)

log = get_logger("app.providers.chain")

PUBLIC_DEMO_ONLY_PROVIDERS = frozenset({"gemini"})
PUBLIC_DEMO_ONLY_HOSTS = ("generativelanguage.googleapis.com",)


class PrivacyRuleViolation(RuntimeError):
    """A public-demo-only provider was about to receive private workspace data."""


class AllProvidersFailed(LLMError):
    """Every allowed provider failed (or none is allowed for this workspace). wait (D90): the
    last one was only busy (a limit per minute) and asked for this many seconds."""

    def __init__(self, message: str, *, wait: float | None = None) -> None:
        super().__init__(message)
        self.wait = wait


class StreamBroken(LLMError):
    """A stream failed after some text was already sent."""


@dataclass(frozen=True)
class DataScope:
    """Whose data a request carries. Built from the workspace row, never from user input."""

    workspace_id: object
    is_public_demo: bool

    @classmethod
    def of(cls, workspace) -> "DataScope":
        return cls(workspace_id=workspace.id, is_public_demo=bool(workspace.is_demo))


@dataclass(frozen=True)
class StreamStarted:
    provider: str
    model: str


def is_public_demo_only(client: LLMClient) -> bool:
    if client.provider in PUBLIC_DEMO_ONLY_PROVIDERS:
        return True
    host = urlsplit(getattr(client, "base_url", "") or "").hostname or ""
    return any(host == h or host.endswith("." + h) for h in PUBLIC_DEMO_ONLY_HOSTS)


def _guard(client: LLMClient, scope: DataScope) -> None:
    if is_public_demo_only(client) and not scope.is_public_demo:
        log.error("privacy_rule_blocked_provider", provider=client.provider)
        raise PrivacyRuleViolation(
            f"{client.provider} may only be used for the public demo workspace"
        )


class LLMChain:
    def __init__(
        self,
        clients: Sequence[LLMClient],
        *,
        retries: int = 1,
        backoff_seconds: float = 1.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        budget: Any = None,
        busy_max_wait: float = 0,
    ) -> None:
        self.busy_max_wait = busy_max_wait
        self.clients = list(clients)
        self.retries = max(0, retries)
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        # 9E E3: per-model daily budgets and "off for today" (a ModelBudget); None: no limits
        self.budget = budget

    @classmethod
    def from_settings(
        cls, settings: Settings, clients: Sequence[LLMClient], budget: Any = None
    ) -> "LLMChain":
        return cls(
            clients,
            retries=settings.LLM_RETRIES,
            backoff_seconds=settings.LLM_RETRY_BACKOFF_SECONDS,
            budget=budget,
            busy_max_wait=settings.LLM_BUSY_MAX_WAIT_SECONDS,
        )

    async def _usable(self, client: LLMClient) -> bool:
        return self.budget is None or await self.budget.allow(client)

    async def _no_retry(self, client: LLMClient, exc: LLMNoRetry) -> None:
        if self.budget is not None and exc.kind in ("daily_limit", "model_gone"):
            await self.budget.switch_off(client, exc.kind, exc.wait)

    def clients_for(self, scope: DataScope) -> list[LLMClient]:
        """The clients this workspace's data may be sent to, in fallback order.

        The public demo tries the demo-only providers (Gemini) FIRST, then the rest in
        LLM_PROVIDERS order (9C Q2, pending owner approval): demo guests must not use up the
        college's shared Groq quota."""
        if scope.is_public_demo:
            demo_only = [c for c in self.clients if is_public_demo_only(c)]
            return demo_only + [c for c in self.clients if not is_public_demo_only(c)]
        return [c for c in self.clients if not is_public_demo_only(c)]

    @staticmethod
    def _note(skipped: list[dict] | None, client: LLMClient, reason: str) -> None:
        """The kind of failure only: a provider's own message may repeat the prompt."""
        if skipped is not None:
            skipped.append({"provider": client.provider, "model": client.model, "reason": reason})

    async def _wait(self, attempt: int, busy: float = 0) -> None:
        seconds = max(self.backoff_seconds * (2**attempt), busy)
        if seconds > 0:
            await self._sleep(seconds)

    def _wait_for(self, client: LLMClient, exc: LLMError, scope: DataScope) -> float | None:
        """Seconds to wait before the same provider is asked again; None: go on to the next."""
        if not isinstance(exc, LLMBusy) or not exc.wait or not self.busy_max_wait:
            return 0
        clients = self.clients_for(scope)
        others = clients[clients.index(client) + 1 :]
        if exc.wait > self.busy_max_wait or any(c.provider != "ollama" for c in others):
            return None
        return exc.wait + 0.5

    def _attempts(self, scope: DataScope):
        for client in self.clients_for(scope):
            for attempt in range(self.retries + 1):
                yield client, attempt

    async def complete(
        self, messages: Sequence[ChatMessage], *, scope: DataScope, **options
    ) -> LLMResult:
        errors: list[str] = []
        busy: float = 0
        asked_to_wait: float | None = None
        skip: set[int] = set()  # clients that said "don't try me again" (9C2 AN4)
        for client, attempt in self._attempts(scope):
            if id(client) in skip:
                continue
            if attempt:
                await self._wait(attempt - 1, busy)
            _guard(client, scope)
            if not await self._usable(client):  # 9E E3: its budget is used, or it is off today
                skip.add(id(client))
                continue
            try:
                return await client.complete(messages, **options)
            except LLMError as exc:
                errors.append(str(exc))
                asked_to_wait = exc.wait if isinstance(exc, LLMBusy) else asked_to_wait
                log.warning("llm_call_failed", provider=client.provider, attempt=attempt + 1)
                if isinstance(exc, LLMNoRetry):
                    skip.add(id(client))
                    await self._no_retry(client, exc)
                wait = self._wait_for(client, exc, scope)
                busy = wait or 0
                if wait is None:
                    skip.add(id(client))
        raise AllProvidersFailed(
            "; ".join(errors) or "no provider is allowed for this workspace", wait=asked_to_wait
        )

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        scope: DataScope,
        still_hidden: Callable[[], bool] | None = None,
        skipped: list[dict] | None = None,
        **options,
    ) -> AsyncIterator[StreamStarted | str]:
        """Yields StreamStarted(provider, model) at the start of each attempt that sends
        text, then text pieces. A consumer starts its text again at every StreamStarted.

        still_hidden (9C2 AN7): True while the consumer has shown nothing to the reader (its
        NOT_FOUND gate is still holding the start of the reply). A failure then is not a
        broken answer: the next provider is tried, as if no text had arrived.

        skipped (D88): filled with every model that did not answer and why, for the trace."""
        errors: list[str] = []
        busy: float = 0
        skip: set[int] = set()
        for client, attempt in self._attempts(scope):
            if id(client) in skip:
                continue
            if attempt:
                await self._wait(attempt - 1, busy)
            _guard(client, scope)
            if not await self._usable(client):  # 9E E3
                skip.add(id(client))
                self._note(skipped, client, "off_or_used_up_today")
                continue
            sent_text = False
            try:
                async for piece in client.stream(messages, **dict(options)):
                    if not sent_text:
                        sent_text = True
                        yield StreamStarted(client.provider, client.model)
                    yield piece
            except LLMError as exc:
                log.warning(
                    "llm_stream_failed",
                    provider=client.provider,
                    attempt=attempt + 1,
                    after_text=sent_text,
                )
                if sent_text and not (still_hidden is not None and still_hidden()):
                    raise StreamBroken(str(exc)) from exc
                errors.append(str(exc))
                self._note(skipped, client, getattr(exc, "kind", None) or type(exc).__name__)
                if isinstance(exc, LLMCut):
                    options["reasoning_effort"] = "none"  # gpt-oss: its smallest, "low"
                if isinstance(exc, LLMNoRetry):
                    skip.add(id(client))
                    await self._no_retry(client, exc)
                wait = self._wait_for(client, exc, scope)
                busy = wait or 0
                if wait is None:
                    skip.add(id(client))
                continue
            if not sent_text:  # an empty reply still counts as an answer from this provider
                yield StreamStarted(client.provider, client.model)
            return
        raise AllProvidersFailed("; ".join(errors) or "no provider is allowed for this workspace")
