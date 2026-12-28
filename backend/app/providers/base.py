"""Provider interfaces: LLM chat, embeddings and email. Real and fake providers share them."""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Protocol, TypedDict


class ChatMessage(TypedDict):
    role: str  # "system" | "user" | "assistant" (OpenAI-compatible)
    content: str


@dataclass(frozen=True)
class LLMResult:
    text: str
    provider: str
    model: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass(frozen=True)
class LLMUsage:
    prompt_tokens: int | None
    completion_tokens: int | None
    cut: bool = False  # the reply hit max_tokens: its end is missing (D81)


class ProviderNotAvailableError(RuntimeError):
    """A provider named in the settings can't be built (unknown name or missing API key)."""


class LLMError(Exception):
    """A provider call failed (timeout, HTTP error, bad reply). Callers may fall back.

    reason: what to tell the reader: unavailable, timeout, rate_limited (a limit per minute),
    daily_limit, or error (the provider answered, but not with an answer)."""

    reason = "unavailable"


class LLMTimeout(LLMError):
    """The provider did not answer in time."""

    reason = "timeout"


class LLMCut(LLMError):
    """D81: hidden thinking used the whole answer budget, no text came: think less next time."""

    reason = "error"


class LLMBusy(LLMError):
    """D86: the free tier's limit per MINUTE is used up. `wait`: the seconds the provider asks
    for (its Retry-After), None when it does not say."""

    reason = "rate_limited"

    def __init__(self, message: str, *, wait: float | None = None) -> None:
        super().__init__(message)
        self.wait = wait


class LLMNoRetry(LLMError):
    """9C2 AN4: trying the SAME provider again can't help (its daily limit is used up, or it
    refused the request with a 4xx): go straight to the next provider.

    kind (9E E3): "daily_limit" and "model_gone" (a retired model: 404 model_not_found,
    "decommissioned") switch the model off; "refused" (a bad key, a bad request) only skips it
    for this question. wait (D91): the seconds after which the provider says the daily limit has
    room again. Groq counts the last 24 hours, not a calendar day, so this is often minutes."""

    def __init__(self, message: str, *, kind: str = "refused", wait: float | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.reason = "daily_limit" if kind == "daily_limit" else "error"
        self.wait = wait


class LLMClient(Protocol):
    """An OpenAI-compatible chat model.

    stream() yields text pieces. If the provider reports token usage, it is passed to the
    optional `on_usage` callback option (a client may never call it).
    """

    provider: str
    model: str

    async def complete(self, messages: Sequence[ChatMessage], **options) -> LLMResult: ...

    def stream(self, messages: Sequence[ChatMessage], **options) -> AsyncIterator[str]: ...


class EmbeddingError(Exception):
    """Embedding failed and retrying will not help (wrong model name, bad reply)."""


class EmbeddingUnavailable(EmbeddingError):
    """The embedding service could not be reached or was busy: worth retrying later."""


class Embedder(Protocol):
    dim: int

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    text: str


class EmailSender(Protocol):
    async def send(self, message: EmailMessage) -> None: ...
