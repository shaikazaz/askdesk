"""One client for every OpenAI-compatible chat API: Ollama, Groq and Gemini (SPEC E1).

- complete(): POST {base_url}/chat/completions, one JSON reply.
- stream(): the same with "stream": true; the reply is Server-Sent Events ("data: {...}"
  lines, ending with "data: [DONE]"). Token usage comes in the last event when the
  provider supports stream_options.include_usage.
Every failure (no connection, timeout, HTTP error, broken reply) raises LLMError, so the
provider chain can retry or fall back. API keys are sent in a header and never logged.
"""

import json
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import replace
from typing import Any

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.providers.base import (
    ChatMessage,
    LLMBusy,
    LLMCut,
    LLMError,
    LLMNoRetry,
    LLMResult,
    LLMTimeout,
    LLMUsage,
    ProviderNotAvailableError,
)

log = get_logger("app.providers.llm")

# Ollama's OpenAI endpoint silently cuts prompts longer than its context window
# (OLLAMA_CONTEXT_LENGTH). If it reports far fewer prompt tokens than we sent, say so.
TRUNCATION_RATIO = 0.8


def estimate_tokens(messages: Sequence[ChatMessage]) -> int:
    from app.services.rag.chunking.chunking import count_tokens  # same estimate as the chunker

    return sum(count_tokens(m["content"]) for m in messages)


class OpenAICompatibleLLM:
    def __init__(
        self,
        *,
        provider: str,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 180,
        max_tokens: int = 700,
        temperature: float = 0.1,
        warn_on_truncation: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a mock transport
    ) -> None:
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._api_key = api_key
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.warn_on_truncation = warn_on_truncation
        self._transport = transport

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout or self.timeout, connect=10),
            headers=headers,
            transport=self._transport,
        )

    def _body(self, messages: Sequence[ChatMessage], stream: bool, options: dict) -> dict:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            "temperature": options.get("temperature", self.temperature),
            "max_tokens": options.get("max_tokens", self.max_tokens),
            "stream": stream,
        }
        if stream:
            body["stream_options"] = {"include_usage": True}
        if self.provider == "openai":  # its newer models refuse the two older fields
            body["max_completion_tokens"] = body.pop("max_tokens")
            del body["temperature"]
        if schema := options.get("json_schema"):
            body |= self._json_format(schema)
        effort = options.get("reasoning_effort")
        if effort and self.provider == "groq":  # Ollama's endpoint has no such field
            # gpt-oss has no "none": "low" is its smallest setting
            if effort == "none" and self.model.startswith("openai/gpt-oss"):
                effort = "low"
            body["reasoning_effort"] = effort
        return body

    def _json_format(self, schema: dict) -> dict:
        """D90: ask for JSON of this schema, as far as the provider can force it. The reply is
        validated by the caller in every case."""
        if self.provider == "claude":  # its compatible endpoint has no response_format
            return {}
        if self.provider == "groq" and not self.model.startswith("openai/gpt-oss"):
            return {"response_format": {"type": "json_object"}}
        return {"response_format": {"type": "json_schema", "json_schema": schema}}

    def _check_usage(self, messages: Sequence[ChatMessage], usage: LLMUsage) -> None:
        if not self.warn_on_truncation or usage.prompt_tokens is None:
            return
        sent = estimate_tokens(messages)
        if usage.prompt_tokens < sent * TRUNCATION_RATIO:
            log.warning(
                "llm_prompt_truncated",
                provider=self.provider,
                model=self.model,
                prompt_tokens=usage.prompt_tokens,
                estimated_tokens=sent,
                hint="Set OLLAMA_CONTEXT_LENGTH=8192 for Ollama and restart it.",
            )

    def _check_finish(self, choice: dict) -> None:
        """finish_reason "length": the reply hit max_tokens and is cut. Reasoning models
        (Groq gpt-oss) spend hidden reasoning tokens from the same budget: with 700 they once
        used all of it and sent no answer at all (owner's Q4 on Groq, 2026-12-16)."""
        if choice.get("finish_reason") == "length":
            log.warning(
                "llm_answer_cut",
                provider=self.provider,
                model=self.model,
                max_tokens=self.max_tokens,
                hint="Raise LLM_MAX_TOKENS.",
            )

    async def complete(self, messages: Sequence[ChatMessage], **options) -> LLMResult:
        async with self._client(options.get("timeout")) as client:
            try:
                response = await client.post(
                    "/chat/completions", json=self._body(messages, False, options)
                )
            except httpx.TransportError as exc:
                raise _no_connection(self.provider, exc) from exc
            _raise_for_status(self.provider, response)
            try:
                data = response.json()
                text = data["choices"][0]["message"]["content"] or ""
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise LLMError(f"{self.provider}: reply without an answer") from exc
            self._check_finish(data["choices"][0])
            if not text.strip() and data["choices"][0].get("finish_reason") == "length":
                # 9C2 AN5: reasoning used the whole budget: not an answer, try the next one
                raise LLMCut(f"{self.provider}: the reply was cut before any text")
        usage = _usage(data.get("usage"))
        self._check_usage(messages, usage)
        return LLMResult(
            text=text,
            provider=self.provider,
            model=self.model,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
        )

    async def stream(self, messages: Sequence[ChatMessage], **options) -> AsyncIterator[str]:
        on_usage: Callable[[LLMUsage], None] | None = options.pop("on_usage", None)
        body = self._body(messages, True, options)
        got_text = cut = False
        async with self._client(options.get("timeout")) as client:
            try:
                async with client.stream("POST", "/chat/completions", json=body) as response:
                    if response.status_code >= 400:
                        await response.aread()
                    _raise_for_status(self.provider, response)
                    async for line in response.aiter_lines():
                        event = _parse_sse_line(self.provider, line)
                        if event is None:
                            continue
                        if event == "[DONE]":
                            break
                        if event.get("usage"):
                            usage = _usage(event["usage"])
                            self._check_usage(messages, usage)
                            if on_usage:
                                on_usage(replace(usage, cut=cut))
                        for choice in event.get("choices") or []:
                            self._check_finish(choice)
                            cut = cut or choice.get("finish_reason") == "length"
                            piece = (choice.get("delta") or {}).get("content")
                            if piece:
                                got_text = True
                                yield piece
            except httpx.TransportError as exc:  # also a timeout in the middle of the stream
                raise _no_connection(self.provider, exc) from exc
        if cut and not got_text:  # 9C2 AN5: an empty, cut reply: let the chain fall back
            raise LLMCut(f"{self.provider}: the reply was cut before any text")


def _no_connection(provider: str, exc: httpx.TransportError) -> LLMError:
    kind = LLMTimeout if isinstance(exc, httpx.TimeoutException) else LLMError
    return kind(f"{provider}: could not reach the API, connection failed ({type(exc).__name__})")


def _seconds(retry_after: str | None) -> float | None:
    try:
        return max(0.0, float(retry_after)) if retry_after else None
    except ValueError:  # a date: rare, and no free provider sends one
        return None


def _raise_for_status(provider: str, response: httpx.Response) -> None:
    if response.status_code < 400:
        return
    if response.status_code == 429:
        # Groq's free tier has per-minute AND per-day limits; only the per-minute one is worth
        # waiting for. Its message says which ("tokens per day (TPD)", "requests per day").
        if "per day" in response.text.lower():
            raise LLMNoRetry(
                f"{provider}: daily limit reached (HTTP 429)",
                kind="daily_limit",
                wait=_seconds(response.headers.get("retry-after")),
            )
        raise LLMBusy(
            f"{provider}: rate limited (HTTP 429)",
            wait=_seconds(response.headers.get("retry-after")),
        )
    if response.status_code >= 500 or response.status_code == 408:
        raise LLMError(f"{provider}: server error (HTTP {response.status_code})")
    # 4xx: wrong model name, bad key, ... The provider's message never holds our key.
    # 9C2 AN3: the body may be any JSON (a list, null), not only an error object.
    try:
        body = response.json()
        detail = str(body.get("error", "") if isinstance(body, dict) else body)[:200]
    except ValueError:
        detail = response.text[:200]
    # 9C2 AN4: the same request would be refused again: no retry on this provider
    # 9E E3: a retired model (llama-3.1-8b-instant was, on 2026-12-16) is off for the day
    gone = response.status_code == 404 or any(
        w in detail.lower() for w in ("model_not_found", "decommissioned", "does not exist")
    )
    raise LLMNoRetry(
        f"{provider}: request refused (HTTP {response.status_code}) {detail}",
        kind="model_gone" if gone else "refused",
    )


def _parse_sse_line(provider: str, line: str) -> dict | str | None:
    line = line.strip()
    if not line.startswith("data:"):
        return None  # blank lines, comments (": keep-alive") and other fields
    payload = line[len("data:") :].strip()
    if payload == "[DONE]":
        return "[DONE]"
    try:
        event = json.loads(payload)
    except ValueError as exc:
        raise LLMError(f"{provider}: broken stream event") from exc
    if isinstance(event, dict) and event.get("error"):
        raise LLMError(f"{provider}: error in stream: {str(event['error'])[:200]}")
    return event if isinstance(event, dict) else None


def _usage(raw: Any) -> LLMUsage:
    if not isinstance(raw, dict):
        return LLMUsage(None, None)
    return LLMUsage(raw.get("prompt_tokens"), raw.get("completion_tokens"))


# --- builders (registered in providers.factory) --------------------------------------------


def _common(s: Settings, *, cloud: bool = False) -> dict:
    return {
        # 9C2 AN4: a cold local model may need minutes; a cloud API that is silent for
        # 30 s is down or overloaded, so the next provider gets the turn sooner.
        "timeout": s.CLOUD_LLM_TIMEOUT_SECONDS if cloud else s.LLM_TIMEOUT_SECONDS,
        "max_tokens": s.LLM_MAX_TOKENS,
        "temperature": s.LLM_TEMPERATURE,
    }


def key_is_set(s: Settings, name: str) -> bool:
    """A real key: not empty and not the .env.example placeholder ("your-...")."""
    secret = getattr(s, name)
    value = secret.get_secret_value() if secret is not None else ""
    return bool(value) and not value.startswith("your-")


def _key(s: Settings, name: str) -> str:
    if not key_is_set(s, name):
        raise ProviderNotAvailableError(f"{name} is not set: put it in .env to use this provider")
    return getattr(s, name).get_secret_value()


def build_ollama(s: Settings) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        provider="ollama",
        base_url=s.OLLAMA_BASE_URL.rstrip("/") + "/v1",
        model=s.OLLAMA_CHAT_MODEL,
        warn_on_truncation=True,
        **_common(s),
    )


def build_groq(s: Settings, model: str | None = None) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        provider="groq",
        base_url=s.GROQ_BASE_URL,
        model=model or s.groq_models[0],
        api_key=_key(s, "GROQ_API_KEY"),
        **_common(s, cloud=True),
    )


def build_gemini(s: Settings) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        provider="gemini",
        base_url=s.GEMINI_BASE_URL,
        model=s.GEMINI_MODEL,
        api_key=_key(s, "GEMINI_API_KEY"),
        **_common(s, cloud=True),
    )


def _model(s: Settings, name: str) -> str:
    value = getattr(s, name).strip()
    if not value:
        raise ProviderNotAvailableError(f"{name} is not set: put the model's name in .env")
    return value


def build_openai(s: Settings) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        provider="openai",
        base_url=s.OPENAI_BASE_URL,
        model=_model(s, "OPENAI_MODEL"),
        api_key=_key(s, "OPENAI_API_KEY"),
        **_common(s, cloud=True),
    )


def build_claude(s: Settings) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        provider="claude",
        base_url=s.CLAUDE_BASE_URL,
        model=_model(s, "CLAUDE_MODEL"),
        api_key=_key(s, "ANTHROPIC_API_KEY"),
        **_common(s, cloud=True),
    )


def build_search_rewrite_groq(s: Settings) -> OpenAICompatibleLLM:
    """Groq for the search rewrite (SPEC D6), with its own model: Groq's free tier counts
    requests per model and day, so rewrites don't use up the answers' quota."""
    return OpenAICompatibleLLM(
        provider="groq",
        base_url=s.GROQ_BASE_URL,
        model=s.SEARCH_REWRITE_GROQ_MODEL,
        api_key=_key(s, "GROQ_API_KEY"),
        timeout=s.SEARCH_REWRITE_TIMEOUT_SECONDS,
        max_tokens=300,
        temperature=0.0,
    )
