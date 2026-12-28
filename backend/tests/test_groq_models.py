"""9E E3: the Groq model fallback chain. GROQ_MODELS lists models in order; each is its own
entry in the chain with its own daily budget. A retired model (404) is off for the rest of the
day; a daily-limit 429 only as long as the provider asks (D91). The next one answers."""

import datetime as dt
import uuid

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.providers.base import LLMNoRetry
from app.providers.chain import AllProvidersFailed, DataScope, LLMChain
from app.providers.factory import get_llm_clients
from app.providers.fakes import FakeLLM
from app.providers.openai_compat import _raise_for_status
from app.services.rag.generation.model_budget import ModelBudget

MESSAGES = [{"role": "user", "content": "q"}]
PRIVATE = DataScope(workspace_id=uuid.uuid4(), is_public_demo=False)
DAY = dt.date(2026, 12, 17)


def groq_settings(**kw) -> Settings:
    base = {
        "ENV": "test",
        "LLM_PROVIDERS": ["groq", "ollama"],
        "GROQ_API_KEY": SecretStr("gsk_test_only"),
        "DATABASE_URL": "postgresql+asyncpg://u:p@localhost/x",
    }
    return Settings(_env_file=None, **{**base, **kw})  # type: ignore[call-arg]


# --- settings and the client list -----------------------------------------------------------


def test_groq_models_default_to_the_three_in_order(monkeypatch):
    monkeypatch.delenv("GROQ_MODEL", raising=False)  # a .env that sets it means "one model"
    monkeypatch.delenv("GROQ_MODELS", raising=False)
    s = groq_settings(LLM_FALLBACK=True)
    assert s.groq_models == ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
    clients = get_llm_clients(s)
    assert [(c.provider, c.model) for c in clients] == [
        ("groq", "openai/gpt-oss-20b"),
        ("groq", "openai/gpt-oss-120b"),
        ("groq", "qwen/qwen3.8-27b"),
        ("ollama", s.OLLAMA_CHAT_MODEL),
    ]


def test_groq_model_alone_is_an_alias_for_one_model(monkeypatch):
    monkeypatch.delenv("GROQ_MODELS", raising=False)
    s = groq_settings(GROQ_MODEL="openai/gpt-oss-120b")
    assert s.groq_models == ["openai/gpt-oss-120b"]


def test_groq_models_from_text(monkeypatch):
    monkeypatch.delenv("GROQ_MODELS", raising=False)
    s = groq_settings(GROQ_MODELS="a/one, b/two")
    assert s.groq_models == ["a/one", "b/two"]


# --- telling the errors apart ---------------------------------------------------------------


class _Resp:
    def __init__(self, status, text, headers=None):
        self.status_code, self.text, self.headers = status, text, headers or {}

    def json(self):
        import json

        return json.loads(self.text)


@pytest.mark.parametrize(
    ("status", "body", "kind"),
    [
        (
            429,
            '{"error": {"message": "Rate limit reached ... tokens per day (TPD)"}}',
            "daily_limit",
        ),
        (
            404,
            '{"error": {"code": "model_not_found", "message": "The model does not exist"}}',
            "model_gone",
        ),
        (
            400,
            '{"error": {"code": "model_decommissioned", "message": "decommissioned"}}',
            "model_gone",
        ),
        (401, '{"error": {"message": "Invalid API Key"}}', "refused"),
    ],
)
def test_no_retry_errors_say_why(status, body, kind):
    with pytest.raises(LLMNoRetry) as caught:
        _raise_for_status("groq", _Resp(status, body))  # type: ignore[arg-type]
    assert caught.value.kind == kind


# --- the chain with a per-model budget ------------------------------------------------------


class Raises(FakeLLM):
    def __init__(self, exc, **kw):
        super().__init__(**kw)
        self.exc = exc

    async def complete(self, messages, **options):
        self.calls.append(list(messages))
        raise self.exc


def chain_with(redis, *clients, cap=95):
    settings = groq_settings(GROQ_PER_MODEL_DAILY_CAP=cap)
    budget = ModelBudget(redis, settings, today=lambda: DAY)
    return LLMChain(clients, retries=1, backoff_seconds=0, budget=budget), budget


async def test_a_daily_limit_switches_the_model_off(redis):
    first = Raises(
        LLMNoRetry("groq: daily limit reached", kind="daily_limit"), provider="groq", model="m1"
    )
    second = FakeLLM(["from m2", "again m2"], provider="groq", model="m2")
    chain, _ = chain_with(redis, first, second)
    assert (await chain.complete(MESSAGES, scope=PRIVATE)).model == "m2"
    assert (await chain.complete(MESSAGES, scope=PRIVATE)).text == "again m2"
    assert len(first.calls) == 1  # the second question skipped m1 without calling it


@pytest.mark.parametrize(("retry_after", "off_for"), [("432.5", 433), (None, 1800), ("0", 1800)])
async def test_a_daily_limit_lasts_as_long_as_the_provider_says(redis, retry_after, off_for):
    """24 Dec 2026: Groq said "tokens per day" at 01:15. The limit counts the last 24 hours and
    had room again in minutes, but the backup AI answered every question until midnight."""
    body = '{"error": {"message": "Rate limit reached ... tokens per day (TPD)"}}'
    headers = {"retry-after": retry_after} if retry_after else {}
    with pytest.raises(LLMNoRetry) as caught:
        _raise_for_status("groq", _Resp(429, body, headers))  # type: ignore[arg-type]
    first = Raises(caught.value, provider="groq", model="m1")
    chain, budget = chain_with(redis, first, FakeLLM(["from m2"], provider="ollama", model="m2"))
    assert (await chain.complete(MESSAGES, scope=PRIVATE)).model == "m2"
    left = await redis.ttl(budget._keys(first)[1])
    assert off_for - 5 <= left <= off_for


async def test_the_main_model_answers_again_after_its_pause(redis):
    first = Raises(LLMNoRetry("limit", kind="daily_limit", wait=60), provider="groq", model="m1")
    chain, budget = chain_with(redis, first, FakeLLM(["b"], provider="ollama", model="m2"))
    await chain.complete(MESSAGES, scope=PRIVATE)
    await redis.delete(budget._keys(first)[1])  # the pause is over
    back = FakeLLM(["main again"], provider="groq", model="m1")
    chain.clients[0] = back
    assert (await chain.complete(MESSAGES, scope=PRIVATE)).text == "main again"


async def test_a_retired_model_stays_off_for_the_day(redis):
    gone = Raises(LLMNoRetry("x", kind="model_gone", wait=5), provider="groq", model="old")
    chain, budget = chain_with(redis, gone, FakeLLM(["b"], provider="ollama", model="m2"))
    await chain.complete(MESSAGES, scope=PRIVATE)
    assert await redis.ttl(budget._keys(gone)[1]) > 24 * 3600


async def test_a_retired_model_is_switched_off_and_logged(redis, caplog):
    gone = Raises(
        LLMNoRetry("groq: model_not_found", kind="model_gone"), provider="groq", model="old"
    )
    ollama = FakeLLM(["local"], provider="ollama", model="qwen")
    chain, budget = chain_with(redis, gone, ollama)
    assert (await chain.complete(MESSAGES, scope=PRIVATE)).text == "local"
    assert await budget.is_off(gone)


async def test_each_model_has_its_own_daily_budget(redis):
    m1 = FakeLLM(["a", "b", "c"], provider="groq", model="m1")
    m2 = FakeLLM(["d", "e", "f"], provider="groq", model="m2")
    chain, _ = chain_with(redis, m1, m2, cap=2)
    answers = [(await chain.complete(MESSAGES, scope=PRIVATE)).model for _ in range(4)]
    assert answers == ["m1", "m1", "m2", "m2"]  # m1's 2 calls are used, then m2


async def test_local_models_have_no_daily_budget(redis):
    local = FakeLLM(["x"] * 5, provider="ollama", model="qwen")
    chain, _ = chain_with(redis, local, cap=1)
    for _ in range(3):
        assert (await chain.complete(MESSAGES, scope=PRIVATE)).provider == "ollama"


async def test_the_stream_skips_a_switched_off_model(redis):
    first = FakeLLM(["never"], provider="groq", model="m1")
    second = FakeLLM(["streamed"], provider="groq", model="m2")
    chain, budget = chain_with(redis, first, second)
    await budget.switch_off(first, "daily_limit")
    pieces = [p async for p in chain.stream(MESSAGES, scope=PRIVATE)]
    assert "".join(p for p in pieces if isinstance(p, str)) == "streamed"
    assert first.calls == []


async def test_without_redis_the_budget_lets_calls_through(caplog):
    class Down:
        async def exists(self, *a):
            raise ConnectionError("redis down")

        async def incr(self, *a):
            raise ConnectionError("redis down")

    budget = ModelBudget(Down(), groq_settings(), today=lambda: DAY)
    assert await budget.allow(FakeLLM(provider="groq", model="m1")) is True


async def test_a_model_that_is_off_says_why_and_until_when(redis):
    """Only a time that Groq named itself is passed on, never our own guess."""
    groq = FakeLLM(["never"], provider="groq", model="m1")
    chain, budget = chain_with(redis, groq)
    await budget.switch_off(groq, "daily_limit", wait=600)
    with pytest.raises(AllProvidersFailed) as named:
        await chain.complete(MESSAGES, scope=PRIVATE)
    assert named.value.reason == "daily_limit" and 590 < named.value.wait <= 600
    await budget.switch_off(groq, "daily_limit")
    with pytest.raises(AllProvidersFailed) as guessed:
        await chain.complete(MESSAGES, scope=PRIVATE)
    assert (guessed.value.reason, guessed.value.wait) == ("daily_limit", None)
    assert groq.calls == []
