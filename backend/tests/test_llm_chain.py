"""Provider chain: fallback order, retries and the Gemini privacy rule (SPEC E1, E6, D4).

PRIVACY RULE: a private workspace must never reach the Gemini client, even when Gemini is
in LLM_PROVIDERS and every other provider fails. The "gemini" clients here are spies
(FakeLLM with provider="gemini"): their .calls list must stay empty.
"""

import uuid

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.providers.base import LLMBusy, LLMCut, LLMError
from app.providers.chain import (
    AllProvidersFailed,
    DataScope,
    LLMChain,
    PrivacyRuleViolation,
    StreamBroken,
    StreamStarted,
    _guard,
    is_public_demo_only,
)
from app.providers.factory import get_llm_chain
from app.providers.fakes import FakeLLM
from app.providers.openai_compat import OpenAICompatibleLLM

MESSAGES = [{"role": "user", "content": "q"}]
PRIVATE = DataScope(workspace_id=uuid.uuid4(), is_public_demo=False)
DEMO = DataScope(workspace_id=uuid.uuid4(), is_public_demo=True)
ALWAYS_FAILS = 99


def chain(*clients, retries=1) -> LLMChain:
    return LLMChain(clients, retries=retries, backoff_seconds=0)


async def collect(stream) -> list:
    return [item async for item in stream]


# --- fallback and retries ------------------------------------------------------------------


async def test_first_provider_answers():
    first, second = FakeLLM(["one"], provider="ollama"), FakeLLM(["two"], provider="groq")
    result = await chain(first, second).complete(MESSAGES, scope=PRIVATE)
    assert result.text == "one"
    assert second.calls == []


async def test_retry_then_success_on_the_same_provider():
    first = FakeLLM(["one"], provider="ollama", fail_times=1)
    second = FakeLLM(["two"], provider="groq")
    result = await chain(first, second, retries=1).complete(MESSAGES, scope=PRIVATE)
    assert result.text == "one"
    assert len(first.calls) == 2 and second.calls == []


async def test_fallback_after_retries_in_order():
    first = FakeLLM(provider="ollama", fail_times=ALWAYS_FAILS)
    second = FakeLLM(["two"], provider="groq")
    result = await chain(first, second, retries=2).complete(MESSAGES, scope=PRIVATE)
    assert result.text == "two"
    assert len(first.calls) == 3  # 1 try + 2 retries


async def test_all_failing_raises_all_providers_failed():
    first = FakeLLM(provider="ollama", fail_times=ALWAYS_FAILS)
    with pytest.raises(AllProvidersFailed):
        await chain(first).complete(MESSAGES, scope=PRIVATE)


class Busy(FakeLLM):
    """The free limit per minute is used up for the first `times` calls (D86)."""

    def __init__(self, *replies, wait, times=1, **kw):
        super().__init__(list(replies), **kw)
        self.wait, self.times = wait, times

    def _next_reply(self, messages):
        if self.times:
            self.times -= 1
            self.calls.append(list(messages))
            raise LLMBusy("rate limited", wait=self.wait)
        return super()._next_reply(messages)


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize(
    ("wait", "next_provider", "waits", "answer"),
    [
        (12, "ollama", [12.5], "good"),  # worth waiting for: the local model is slow and weak
        (80, "ollama", [], "next"),  # too long
        (12, "groq", [], "next"),  # another cloud model can answer now
        (None, "ollama", [1.0], "good"),  # no Retry-After: the normal short retry
    ],
)
async def test_limit_per_minute(streamed, wait, next_provider, waits, answer):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    llms = LLMChain(
        [
            Busy("good", wait=wait, provider="groq", model="a"),
            FakeLLM(["next"], provider=next_provider, model="b"),
        ],
        retries=1,
        backoff_seconds=1,
        busy_max_wait=45,
        sleep=sleep,
    )
    if streamed:
        pieces = await collect(llms.stream(MESSAGES, scope=PRIVATE))
        text = "".join(p for p in pieces if isinstance(p, str))
    else:
        text = (await llms.complete(MESSAGES, scope=PRIVATE)).text
    assert text == answer
    assert slept == waits


async def test_backoff_waits_grow():
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)

    llm = FakeLLM(provider="ollama", fail_times=ALWAYS_FAILS)
    c = LLMChain([llm], retries=2, backoff_seconds=0.5, sleep=fake_sleep)
    with pytest.raises(AllProvidersFailed):
        await c.complete(MESSAGES, scope=PRIVATE)
    assert waits == [0.5, 1.0]


async def test_stream_reports_the_provider_then_text():
    first = FakeLLM(provider="ollama", fail_times=ALWAYS_FAILS)
    second = FakeLLM(["Hi [S1]."], provider="groq", model="llama", stream_chunk_size=3)
    items = await collect(chain(first, second).stream(MESSAGES, scope=PRIVATE))
    assert items[0] == StreamStarted("groq", "llama")
    assert "".join(items[1:]) == "Hi [S1]."


async def test_stream_broken_after_text_is_not_retried():
    first = FakeLLM(["abcdefgh"], provider="ollama", stream_chunk_size=2, fail_after_pieces=2)
    second = FakeLLM(["never"], provider="groq")
    got = []
    with pytest.raises(StreamBroken):
        async for item in chain(first, second).stream(MESSAGES, scope=PRIVATE):
            got.append(item)
    assert got[1:] == ["ab", "cd"]
    assert len(first.calls) == 1 and second.calls == []


async def test_empty_stream_still_reports_the_provider():
    items = await collect(chain(FakeLLM([""], provider="ollama")).stream(MESSAGES, scope=PRIVATE))
    assert items == [StreamStarted("ollama", "fake-chat")]


# --- PRIVACY RULE: Gemini only for the public demo workspace -------------------------------


async def test_private_workspace_skips_gemini_even_when_it_is_listed_first():
    gemini = FakeLLM(["from gemini"], provider="gemini")
    ollama = FakeLLM(["from ollama"], provider="ollama")
    result = await chain(gemini, ollama).complete(MESSAGES, scope=PRIVATE)
    assert result.text == "from ollama"
    assert gemini.calls == []


async def test_private_workspace_never_falls_back_to_gemini_complete():
    ollama = FakeLLM(provider="ollama", fail_times=ALWAYS_FAILS)
    groq = FakeLLM(provider="groq", fail_times=ALWAYS_FAILS)
    gemini = FakeLLM(["leak"], provider="gemini")
    with pytest.raises(AllProvidersFailed):
        await chain(ollama, groq, gemini).complete(MESSAGES, scope=PRIVATE)
    assert gemini.calls == []
    assert len(ollama.calls) == 2 and len(groq.calls) == 2


async def test_private_workspace_never_falls_back_to_gemini_stream():
    ollama = FakeLLM(provider="ollama", fail_times=ALWAYS_FAILS)
    gemini = FakeLLM(["leak"], provider="gemini")
    with pytest.raises(AllProvidersFailed):
        await collect(chain(ollama, gemini).stream(MESSAGES, scope=PRIVATE))
    assert gemini.calls == []


async def test_private_workspace_with_only_gemini_gets_no_provider():
    gemini = FakeLLM(["leak"], provider="gemini")
    with pytest.raises(AllProvidersFailed, match="no provider"):
        await chain(gemini).complete(MESSAGES, scope=PRIVATE)
    with pytest.raises(AllProvidersFailed, match="no provider"):
        await collect(chain(gemini).stream(MESSAGES, scope=PRIVATE))
    assert gemini.calls == []


async def test_public_demo_workspace_tries_gemini_first_then_falls_back():
    # 9C Q2: demo guests must not use up the college's Groq quota
    groq = FakeLLM(["groq answer"], provider="groq")
    gemini = FakeLLM(["demo answer"], provider="gemini")
    result = await chain(groq, gemini).complete(MESSAGES, scope=DEMO)
    assert result.text == "demo answer" and groq.calls == []
    broken = FakeLLM(provider="gemini", fail_times=ALWAYS_FAILS)
    items = await collect(chain(groq, broken).stream(MESSAGES, scope=DEMO))
    assert items[0].provider == "groq"


def test_clients_for_filters_gemini_only_for_private_workspaces():
    ollama, gemini = FakeLLM(provider="ollama"), FakeLLM(provider="gemini")
    c = chain(ollama, gemini)
    assert c.clients_for(PRIVATE) == [ollama]
    assert c.clients_for(DEMO) == [gemini, ollama]  # 9C Q2: Gemini first for the demo


def test_guard_blocks_gemini_for_private_data_as_a_second_check():
    with pytest.raises(PrivacyRuleViolation):
        _guard(FakeLLM(provider="gemini"), PRIVATE)
    _guard(FakeLLM(provider="gemini"), DEMO)  # allowed
    _guard(FakeLLM(provider="ollama"), PRIVATE)  # allowed


async def test_guard_runs_even_if_the_filter_is_bypassed():
    """If someone breaks clients_for(), the guard still stops the call."""
    gemini = FakeLLM(["leak"], provider="gemini")
    c = chain(gemini)
    c.clients_for = lambda scope: [gemini]  # type: ignore[method-assign]
    with pytest.raises(PrivacyRuleViolation):
        await c.complete(MESSAGES, scope=PRIVATE)
    with pytest.raises(PrivacyRuleViolation):
        await collect(c.stream(MESSAGES, scope=PRIVATE))
    assert gemini.calls == []


def test_a_client_pointing_at_googles_api_counts_as_gemini_whatever_its_name():
    disguised = OpenAICompatibleLLM(
        provider="groq",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        model="m",
    )
    assert is_public_demo_only(disguised)
    assert not is_public_demo_only(FakeLLM(provider="ollama"))


def test_scope_comes_from_the_workspace_flag():
    class Ws:
        id = uuid.uuid4()
        is_demo = False

    assert DataScope.of(Ws()).is_public_demo is False
    Ws.is_demo = True
    assert DataScope.of(Ws()).is_public_demo is True


def test_real_chain_from_settings_keeps_the_order_and_the_rule():
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        DATABASE_URL="postgresql+asyncpg://u:p@db/x",
        REDIS_URL="redis://r:6379/0",
        JWT_SECRET="p" * 40,
        LLM_PROVIDERS="gemini,ollama,groq",
        LLM_FALLBACK=True,
        GROQ_MODELS="a/first,b/second",  # explicit: the container env may set GROQ_MODEL
        GROQ_API_KEY=SecretStr("g" * 20),
        GEMINI_API_KEY=SecretStr("x" * 20),
    )
    c = get_llm_chain(settings)
    # 9E E3: "groq" is one entry per model in GROQ_MODELS (the three defaults here)
    assert [x.provider for x in c.clients] == ["gemini", "ollama", "groq", "groq"]
    assert [x.model for x in c.clients[2:]] == ["a/first", "b/second"]
    assert [x.provider for x in c.clients_for(PRIVATE)] == ["ollama", "groq", "groq"]
    assert c.retries == settings.LLM_RETRIES


def test_llm_error_is_the_base_of_chain_errors():
    assert issubclass(AllProvidersFailed, LLMError)
    assert issubclass(StreamBroken, LLMError)
    assert not issubclass(PrivacyRuleViolation, LLMError)  # never caught as a fallback


# --- 9C2 AN4, AN7 -----------------------------------------------------------------------------


async def test_a_daily_limit_is_not_retried_on_the_same_provider():
    from app.providers.base import LLMNoRetry

    class DailyLimit(FakeLLM):
        async def complete(self, messages, **options):
            self.calls.append(list(messages))
            raise LLMNoRetry("groq: daily limit reached (HTTP 429)")

    groq = DailyLimit(provider="groq")
    ollama = FakeLLM(["local answer"], provider="ollama")
    result = await LLMChain([groq, ollama], retries=2, backoff_seconds=0).complete(
        MESSAGES, scope=PRIVATE
    )
    assert result.text == "local answer"
    assert len(groq.calls) == 1  # not 3


async def test_a_failure_while_nothing_was_shown_falls_back():
    # AN7: the NOT_FOUND gate held "NOT_FO": the reader saw nothing, so this is not a broken
    # answer: the next provider answers instead.
    first = FakeLLM(
        ["NOT_FOUND and more"], provider="groq", stream_chunk_size=6, fail_after_pieces=1
    )
    second = FakeLLM(["real answer [S1]"], provider="ollama")
    chain = LLMChain([first, second], retries=0, backoff_seconds=0)
    items = await collect(chain.stream(MESSAGES, scope=PRIVATE, still_hidden=lambda: True))
    assert [i.provider for i in items if isinstance(i, StreamStarted)] == ["groq", "ollama"]
    assert "".join(i for i in items if isinstance(i, str)).endswith("real answer [S1]")
    with pytest.raises(StreamBroken):  # text already shown: still a broken stream
        await collect(
            LLMChain(
                [
                    FakeLLM(
                        ["abcdefgh"], provider="groq", stream_chunk_size=2, fail_after_pieces=1
                    ),
                    second,
                ],
                retries=0,
                backoff_seconds=0,
            ).stream(MESSAGES, scope=PRIVATE, still_hidden=lambda: False)
        )


async def test_after_a_reply_cut_by_thinking_the_next_attempt_thinks_less():
    from app.providers.base import LLMCut

    seen = []

    class Thinker(FakeLLM):
        async def stream(self, messages, **options):
            seen.append(options.get("reasoning_effort"))
            if len(seen) == 1:
                raise LLMCut("groq: the reply was cut before any text")
            async for piece in super().stream(messages, **options):
                yield piece

    c = chain(Thinker(["ok"], provider="groq"), retries=1)
    out = [p async for p in c.stream(MESSAGES, scope=PRIVATE)]
    assert seen == [None, "none"] and out[-1] == "ok"


class CutAfterBusy(Busy):
    """D102, 27 Dec 2026: the limit per minute, then a reply that thinking used up."""

    def _next_reply(self, messages):
        if not self.times and not getattr(self, "was_cut", False):
            self.was_cut = True
            self.calls.append(list(messages))
            raise LLMCut("cut before any text")
        return super()._next_reply(messages)


@pytest.mark.parametrize(("retries", "answered"), [(1, True), (0, False)])
async def test_a_wait_for_the_limit_is_not_a_failed_try(retries, answered):
    async def sleep(seconds):
        pass

    llm = CutAfterBusy("good", wait=12, provider="groq", model="a")
    llms = LLMChain([llm], retries=retries, busy_max_wait=60, sleep=sleep)
    if answered:
        assert (await llms.complete(MESSAGES, scope=PRIVATE)).text == "good"
        assert len(llm.calls) == 3
    else:
        with pytest.raises(AllProvidersFailed):
            await llms.complete(MESSAGES, scope=PRIVATE)
        assert len(llm.calls) == 1


async def test_a_limit_that_never_ends_stops_after_the_extra_try():
    async def sleep(seconds):
        pass

    llm = Busy("never", wait=12, times=99, provider="groq", model="a")
    with pytest.raises(AllProvidersFailed) as failed:
        await LLMChain([llm], retries=1, busy_max_wait=60, sleep=sleep).complete(
            MESSAGES, scope=PRIVATE
        )
    assert len(llm.calls) == 3
    assert (failed.value.reason, failed.value.wait) == ("rate_limited", 12)
