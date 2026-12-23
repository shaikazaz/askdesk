"""The OpenAI-compatible client (SPEC E1), tested against a mock HTTP server (offline)."""

import json

import httpx
import pytest
import structlog
from pydantic import SecretStr

from app.core.config import Settings
from app.providers.base import LLMBusy, LLMError, ProviderNotAvailableError
from app.providers.openai_compat import (
    OpenAICompatibleLLM,
    build_gemini,
    build_groq,
    build_ollama,
)

MESSAGES = [{"role": "user", "content": "When is the DBMS exam?"}]


def sse(*events: dict | str) -> bytes:
    lines = []
    for e in events:
        if isinstance(e, str) and e.startswith(":"):
            lines.append(e)  # an SSE comment line, not data
        else:
            lines.append("data: " + (e if isinstance(e, str) else json.dumps(e)))
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


def delta(text: str) -> dict:
    return {"choices": [{"index": 0, "delta": {"content": text}}]}


def client_for(handler, **kw) -> OpenAICompatibleLLM:
    defaults = {"provider": "groq", "base_url": "https://llm.test/v1", "model": "m1"}
    return OpenAICompatibleLLM(**{**defaults, **kw}, transport=httpx.MockTransport(handler))


async def test_complete_sends_an_openai_request_and_reads_the_reply():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Monday [S1]."}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4},
            },
        )

    llm = client_for(handler, api_key="k-123", max_tokens=50, temperature=0.0)
    result = await llm.complete(MESSAGES)
    assert (result.text, result.provider, result.model) == ("Monday [S1].", "groq", "m1")
    assert (result.prompt_tokens, result.completion_tokens) == (12, 4)
    request = seen[0]
    assert str(request.url) == "https://llm.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer k-123"
    body = json.loads(request.content)
    assert body == {
        "model": "m1",
        "messages": MESSAGES,
        "temperature": 0.0,
        "max_tokens": 50,
        "stream": False,
    }


async def test_no_key_means_no_authorization_header():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    await client_for(handler).complete(MESSAGES)
    assert "authorization" not in seen[0].headers


async def test_stream_yields_pieces_and_reports_usage():
    def handler(request):
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["stream_options"] == {"include_usage": True}
        return httpx.Response(
            200,
            content=sse(
                delta("NOT"),
                ": keep-alive comment",
                delta("_FOUND"),
                {"choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 3}},
                "[DONE]",
            ),
            headers={"content-type": "text/event-stream"},
        )

    usage = []
    pieces = [p async for p in client_for(handler).stream(MESSAGES, on_usage=usage.append)]
    assert pieces == ["NOT", "_FOUND"]
    assert (usage[0].prompt_tokens, usage[0].completion_tokens) == (30, 3)


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_busy_or_failing_server_raises_llm_error(status):
    llm = client_for(lambda r: httpx.Response(status, json={"error": "busy"}))
    with pytest.raises(LLMError, match=str(status)):
        await llm.complete(MESSAGES)
    with pytest.raises(LLMError, match=str(status)):
        [p async for p in llm.stream(MESSAGES)]


async def test_a_daily_limit_says_so():
    """Groq's daily quota (100 requests, 200,000 tokens per model) is not worth waiting for."""
    body = {"error": {"message": "Rate limit reached on tokens per day (TPD): Limit 200000"}}
    llm = client_for(lambda r: httpx.Response(429, json=body))
    with pytest.raises(LLMError, match="daily limit reached"):
        await llm.complete(MESSAGES)
    with pytest.raises(LLMError, match="daily limit reached"):
        [p async for p in llm.stream(MESSAGES)]
    per_minute = client_for(lambda r: httpx.Response(429, json={"error": "tokens per minute"}))
    with pytest.raises(LLMError, match="rate limited"):
        await per_minute.complete(MESSAGES)


@pytest.mark.parametrize(("header", "wait"), [("12", 12.0), ("soon", None), (None, None)])
async def test_the_limit_per_minute_says_how_long_to_wait(header, wait):
    """D86: Groq's Retry-After, for LLMChain."""
    headers = {"retry-after": header} if header else {}
    llm = client_for(lambda r: httpx.Response(429, json={"error": "per minute"}, headers=headers))
    with pytest.raises(LLMBusy) as busy:
        await llm.complete(MESSAGES)
    assert busy.value.wait == wait


async def test_refused_request_raises_with_the_provider_message():
    llm = client_for(lambda r: httpx.Response(404, json={"error": "model 'x' not found"}))
    with pytest.raises(LLMError, match="model 'x' not found"):
        await llm.complete(MESSAGES)


async def test_connection_failure_raises_llm_error():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(LLMError, match="could not reach"):
        await client_for(handler).complete(MESSAGES)
    with pytest.raises(LLMError, match="connection failed"):
        [p async for p in client_for(handler).stream(MESSAGES)]


async def test_timeout_in_the_middle_of_a_stream_raises_llm_error():
    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield sse(delta("Mon"))
            raise httpx.ReadTimeout("slow")

    llm = client_for(lambda r: httpx.Response(200, stream=Broken()))
    got = []
    with pytest.raises(LLMError):
        async for piece in llm.stream(MESSAGES):
            got.append(piece)
    assert got == ["Mon"]


@pytest.mark.parametrize(
    "reply",
    [{"choices": []}, {"nothing": 1}],
)
async def test_reply_without_an_answer_raises(reply):
    with pytest.raises(LLMError, match="without an answer"):
        await client_for(lambda r: httpx.Response(200, json=reply)).complete(MESSAGES)


async def test_broken_stream_event_raises():
    llm = client_for(lambda r: httpx.Response(200, content=b"data: {not json\n\n"))
    with pytest.raises(LLMError, match="broken"):
        [p async for p in llm.stream(MESSAGES)]


async def test_error_event_inside_a_stream_raises():
    llm = client_for(lambda r: httpx.Response(200, content=sse({"error": "overloaded"})))
    with pytest.raises(LLMError, match="overloaded"):
        [p async for p in llm.stream(MESSAGES)]


async def test_truncated_prompt_is_logged():
    long_messages = [{"role": "user", "content": "word " * 1000}]

    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 1},
            },
        )

    with structlog.testing.capture_logs() as logs:
        await client_for(handler, provider="ollama", warn_on_truncation=True).complete(
            long_messages
        )
    (warning,) = [x for x in logs if x["event"] == "llm_prompt_truncated"]
    assert (warning["prompt_tokens"], warning["estimated_tokens"]) == (200, 1000)
    assert "OLLAMA_CONTEXT_LENGTH" in warning["hint"]


async def test_full_prompt_is_not_logged_as_truncated():
    def handler(request):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 50}},
        )

    with structlog.testing.capture_logs() as logs:
        await client_for(handler, warn_on_truncation=True).complete(MESSAGES)
    assert [x for x in logs if x["event"] == "llm_prompt_truncated"] == []


# --- builders ------------------------------------------------------------------------------

BASE = {
    "DATABASE_URL": "postgresql+asyncpg://u:p@db/x",
    "REDIS_URL": "redis://r:6379/0",
    "JWT_SECRET": "p" * 40,
}


def make_settings(**kw) -> Settings:
    return Settings(_env_file=None, **{**BASE, **kw})  # type: ignore[call-arg]


def test_ollama_uses_its_openai_endpoint_and_chat_model():
    llm = build_ollama(make_settings(OLLAMA_BASE_URL="http://ollama:11434/"))
    assert (llm.provider, llm.base_url, llm.model) == (
        "ollama",
        "http://ollama:11434/v1",
        "qwen2.5:3b",
    )
    assert llm.warn_on_truncation is True


def test_groq_and_gemini_need_their_keys():
    with pytest.raises(ProviderNotAvailableError, match="GROQ_API_KEY"):
        build_groq(make_settings())
    with pytest.raises(ProviderNotAvailableError, match="GEMINI_API_KEY"):
        build_gemini(make_settings(GEMINI_API_KEY="your-gemini-api-key"))  # the .env example


def test_groq_and_gemini_builders_with_keys():
    groq = build_groq(make_settings(GROQ_API_KEY=SecretStr("g" * 20)))
    gemini = build_gemini(make_settings(GEMINI_API_KEY=SecretStr("x" * 20)))
    assert (groq.provider, groq.base_url) == ("groq", "https://api.groq.com/openai/v1")
    assert gemini.provider == "gemini"
    assert "generativelanguage.googleapis.com" in gemini.base_url


async def test_an_answer_cut_by_max_tokens_is_logged():
    """Groq gpt-oss on Q4: all 700 tokens went to hidden reasoning, finish_reason "length"."""

    def handler(request):
        return httpx.Response(
            200,
            content=sse(
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]},
                "[DONE]",
            ),
            headers={"content-type": "text/event-stream"},
        )

    # 9C2 AN5: an EMPTY cut reply is an error (the chain falls back), not "not found"
    with (
        structlog.testing.capture_logs() as logs,
        pytest.raises(LLMError, match="cut before any text"),
    ):
        [p async for p in client_for(handler, max_tokens=700).stream(MESSAGES)]
    (warning,) = [x for x in logs if x["event"] == "llm_answer_cut"]
    assert (warning["provider"], warning["max_tokens"]) == ("groq", 700)


async def test_a_finished_answer_is_not_logged_as_cut():
    def handler(request):
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
        )

    with structlog.testing.capture_logs() as logs:
        await client_for(handler).complete(MESSAGES)
    assert not [x for x in logs if x["event"] == "llm_answer_cut"]


async def test_complete_logs_a_cut_answer_too():
    def handler(request):
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "The ex"}, "finish_reason": "length"}]}
        )

    with structlog.testing.capture_logs() as logs:
        await client_for(handler).complete(MESSAGES)
    assert [x["event"] for x in logs] == ["llm_answer_cut"]


def test_answers_have_room_for_reasoning_by_default():
    """2,000 with the model's own thinking; 1,500 is enough when it thinks less (D81)."""
    settings = make_settings()
    assert settings.LLM_REASONING_EFFORT == "low" and settings.LLM_MAX_TOKENS >= 1500


# --- 9C2 AN3, AN4, AN5 --------------------------------------------------------------------


@pytest.mark.parametrize("body", [b"[1, 2]", b"null", b'"text"'])
async def test_an_error_body_that_is_not_an_object_is_still_an_llm_error(body):
    # AN3: .get() on a list raised AttributeError: no fallback to the next provider
    def handler(request):
        return httpx.Response(400, content=body, headers={"content-type": "application/json"})

    with pytest.raises(LLMError):
        await client_for(handler).complete(MESSAGES)


@pytest.mark.parametrize(
    ("status", "text", "retry"),
    [
        (429, "tokens per day (TPD) limit", False),
        (400, "bad model", False),
        (429, "per minute", True),
        (503, "down", True),
    ],
)
async def test_only_errors_worth_waiting_for_are_retried(status, text, retry):
    from app.providers.base import LLMNoRetry

    def handler(request):
        return httpx.Response(status, json={"error": {"message": text}})

    with pytest.raises(LLMError) as info:
        await client_for(handler).complete(MESSAGES)
    assert isinstance(info.value, LLMNoRetry) is (not retry)


async def test_an_empty_cut_reply_from_complete_is_an_error():
    def handler(request):
        return httpx.Response(
            200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
        )

    with pytest.raises(LLMError, match="cut before any text"):
        await client_for(handler).complete(MESSAGES)


def test_cloud_providers_get_a_short_timeout(settings):
    from app.providers.openai_compat import build_groq, build_ollama

    s = settings.model_copy(update={"GROQ_API_KEY": __import__("pydantic").SecretStr("k")})
    assert build_groq(s).timeout == 30 and build_ollama(s).timeout == 180
