"""Question limits and the daily workspace cap (SPEC E5)."""

import datetime as dt

import pytest
from sqlalchemy import func, select

from app.core import ratelimit
from app.core.config import Settings
from app.models import Message
from app.services.rag.generation.answer_record import DAILY_CAP_MESSAGE
from tests.ask_helpers import ask, last, names, use_llm
from tests.auth_helpers import log_in, make_active_user, make_guest
from tests.factories import make_workspace
from tests.search_helpers import add_verified, make_doc_with_chunks, matching_off

EXAM = "The DBMS end semester exam is on 12 November 2025 in hall B."
ANSWER = "The DBMS exam is on 12 November 2025 [S1]."
Q = "When is the DBMS exam?"


def set_limits(app, **values):
    app.state.settings = app.state.settings.model_copy(update=values)


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [EXAM])
    await matching_off(db_session, workspace)  # test the E5/E6 path, not F3 matching
    return workspace


@pytest.fixture
async def demo(db_session):
    workspace = await make_workspace(db_session, is_demo=True)
    await make_doc_with_chunks(db_session, workspace, [EXAM])
    return workspace


async def as_member(client, session, settings, ws, role="member"):
    user = await make_active_user(session, ws, role=role)
    await log_in(client, session, settings, user)
    return user


async def statuses(client, n, question=Q) -> list[int]:
    return [(await ask(client, question))[0].status_code for _ in range(n)]


async def count_messages(session) -> int:
    return await session.scalar(select(func.count()).select_from(Message))


# --- per user / per IP ---------------------------------------------------------------------


def test_default_limits_match_the_spec(settings):
    assert (settings.MEMBER_ASK_PER_MINUTE, settings.MEMBER_ASK_PER_DAY) == (10, 0)  # D82
    # the code defaults (a developer's .env may still say DAILY_REQUEST_CAP=500)
    defaults = {k: f.default for k, f in Settings.model_fields.items()}
    assert (defaults["DAILY_REQUEST_CAP"], defaults["LLM_GLOBAL_DAILY_CAP"]) == (35, 80)
    assert defaults["DEMO_DAILY_CAP"] == 10
    assert (settings.GUEST_ASK_PER_MINUTE, settings.GUEST_ASK_PER_DAY) == (5, 30)
    assert settings.QUESTION_MAX_CHARS == 500


async def test_members_get_10_questions_a_minute(app, db_client, db_session, settings, ws):
    use_llm(app, *[ANSWER] * 11)
    await as_member(db_client, db_session, settings, ws)
    assert await statuses(db_client, 11) == [200] * 10 + [429]


async def test_the_429_has_retry_after_and_makes_no_llm_call(
    app, db_client, db_session, settings, ws
):
    set_limits(app, MEMBER_ASK_PER_MINUTE=1)
    await as_member(db_client, db_session, settings, ws)
    use_llm(app, ANSWER)
    await ask(db_client, Q)
    llm = use_llm(app, ANSWER)
    before = await count_messages(db_session)
    response, _ = await ask(db_client, Q)
    assert response.status_code == 429
    assert 1 <= int(response.headers["retry-after"]) <= 60
    assert response.json()["error"]["code"] == "rate_limited"
    assert llm.calls == []
    assert await count_messages(db_session) == before  # nothing saved


async def test_daily_limit_per_member(app, db_client, db_session, settings, ws):
    set_limits(app, MEMBER_ASK_PER_DAY=2)
    use_llm(app, *[ANSWER] * 3)
    await as_member(db_client, db_session, settings, ws)
    assert await statuses(db_client, 3) == [200, 200, 429]
    response, _ = await ask(db_client, Q)
    assert "today's question limit" in response.json()["error"]["message"]
    assert int(response.headers["retry-after"]) <= 86400


async def test_no_daily_limit_by_default(app, db_client, db_session, settings, ws):
    """D82: more than the old 15 a day; the minute limit against floods stays."""
    set_limits(app, MEMBER_ASK_PER_MINUTE=100, DAILY_REQUEST_CAP=1000, LLM_GLOBAL_DAILY_CAP=1000)
    use_llm(app, *[ANSWER] * 20)
    await as_member(db_client, db_session, settings, ws)
    assert await statuses(db_client, 19) == [200] * 19
    _, events = await ask(db_client, Q)
    assert last(events)["answer_type"] == "answer"
    assert events[0][1]["remaining_today"] is None  # the chat shows no "questions left"
    assert events[0][1]["daily_limit"] is None


async def test_limits_are_per_account(app, db_client, db_session, settings, ws, make_client):
    set_limits(app, MEMBER_ASK_PER_MINUTE=1)
    use_llm(app, *[ANSWER] * 3)
    await as_member(db_client, db_session, settings, ws)
    other = make_client()
    await as_member(other, db_session, settings, ws)
    assert await statuses(db_client, 2) == [200, 429]
    assert await statuses(other, 1) == [200]


async def test_staff_have_the_member_limits_too(app, db_client, db_session, settings, ws):
    set_limits(app, MEMBER_ASK_PER_MINUTE=1)
    use_llm(app, *[ANSWER] * 2)
    await as_member(db_client, db_session, settings, ws, role="staff")
    assert await statuses(db_client, 2) == [200, 429]


async def test_guests_are_limited_per_ip_not_per_account(
    app, db_client, db_session, settings, demo, make_client
):
    set_limits(app, GUEST_ASK_PER_MINUTE=2)
    use_llm(app, *[ANSWER] * 3)
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    second_guest = make_client()  # a new guest account from the same IP
    await log_in(second_guest, db_session, settings, await make_guest(db_session, demo))
    assert await statuses(db_client, 2) == [200, 200]
    assert await statuses(second_guest, 1) == [429]


async def test_guest_daily_limit_per_ip(app, db_client, db_session, settings, demo):
    set_limits(app, GUEST_ASK_PER_DAY=3)
    use_llm(app, *[ANSWER] * 4)
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    assert await statuses(db_client, 4) == [200, 200, 200, 429]


async def test_guest_default_is_5_a_minute(app, db_client, db_session, settings, demo):
    use_llm(app, *[ANSWER] * 6)
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    assert await statuses(db_client, 6) == [200] * 5 + [429]


async def test_too_long_question_does_not_use_up_the_limit(
    app, db_client, db_session, settings, ws
):
    set_limits(app, MEMBER_ASK_PER_MINUTE=1)
    use_llm(app, ANSWER)
    await as_member(db_client, db_session, settings, ws)
    assert (await ask(db_client, "x" * 501))[0].status_code == 422
    assert await statuses(db_client, 1) == [200]


# --- daily workspace cap -> verified answers only ------------------------------------------


async def test_cap_reached_means_no_llm_call_and_a_clear_message(
    app, db_client, db_session, settings, ws
):
    set_limits(app, DAILY_REQUEST_CAP=1)
    await as_member(db_client, db_session, settings, ws)
    use_llm(app, ANSWER)
    _, first = await ask(db_client, Q)
    assert last(first)["answer_type"] == "answer"
    llm = use_llm(app, ANSWER)
    response, events = await ask(db_client, Q)
    assert response.status_code == 200
    assert events[0][1]["mode"] == "verified_only"
    assert names(events) == ["meta", "error"]
    assert (last(events)["code"], last(events)["message"]) == ("daily_cap", DAILY_CAP_MESSAGE)
    assert llm.calls == []


async def test_cap_reached_still_serves_verified_answers(app, db_client, db_session, settings, ws):
    from sqlalchemy import update

    from app.models import FeatureFlag

    va = await add_verified(db_session, ws)
    # 9C2 TR2: only when verified matching is on (the fixture turns it off)
    await db_session.execute(
        update(FeatureFlag).where(FeatureFlag.workspace_id == ws.id).values(enabled=True)
    )
    set_limits(app, DAILY_REQUEST_CAP=0)
    await as_member(db_client, db_session, settings, ws)
    llm = use_llm(app, ANSWER)
    _, events = await ask(db_client, Q)
    assert names(events) == ["meta", "token", "done"]
    done = last(events)
    assert done["answer_type"] == "verified"
    assert done["content"] == "Verified: 12 November, hall B."
    assert (done["verified"]["id"], done["verified"]["question"]) == (str(va.id), Q)
    assert llm.calls == []
    saved = (
        await db_session.execute(select(Message).where(Message.verified_answer_id == va.id))
    ).scalar_one()
    assert saved.answer_type == "verified"


async def test_follow_up_in_verified_only_mode_is_not_rewritten(
    app, db_client, db_session, settings, ws
):
    await as_member(db_client, db_session, settings, ws)
    use_llm(app, ANSWER)
    _, first = await ask(db_client, Q)
    set_limits(app, DAILY_REQUEST_CAP=1)
    llm = use_llm(app, "rewritten?")
    _, events = await ask(db_client, "and the lab?", conversation_id=last(first)["conversation_id"])
    assert events[0][1]["standalone_question"] == "and the lab?"
    assert llm.calls == []


async def test_weak_questions_do_not_use_the_cap(app, db_client, db_session, settings, ws, redis):
    await as_member(db_client, db_session, settings, ws)
    use_llm(app, ANSWER)
    await ask(db_client, "Who won the cricket world cup?")  # not found, no LLM call
    assert await ratelimit.daily_count(redis, "ws-llm", str(ws.id)) == 0
    await ask(db_client, Q)
    assert await ratelimit.daily_count(redis, "ws-llm", str(ws.id)) == 1


async def test_every_llm_call_counts(app, db_client, db_session, settings, ws, redis):
    # 9C Q3: the follow-up rewrite is a Groq call too (it counted once per question before)
    await as_member(db_client, db_session, settings, ws)
    use_llm(app, ANSWER, "When is the DBMS exam?", ANSWER)
    _, first = await ask(db_client, Q)
    await ask(db_client, "and again?", conversation_id=last(first)["conversation_id"])
    # 1 for the first answer + 2 for the follow-up (rewrite + answer)
    assert await ratelimit.daily_count(redis, "ws-llm", str(ws.id)) == 3
    assert await ratelimit.daily_count(redis, "llm-all", "all") == 3


async def test_the_cap_reached_between_rewrite_and_answer_stops_the_answer(
    app, db_client, db_session, settings, ws, redis
):
    await as_member(db_client, db_session, settings, ws)
    use_llm(app, ANSWER)
    _, first = await ask(db_client, Q)
    set_limits(app, DAILY_REQUEST_CAP=2)  # 1 used: the rewrite may run, the answer may not
    llm = use_llm(app, "When is the DBMS exam?", ANSWER)
    _, events = await ask(db_client, "and again?", conversation_id=last(first)["conversation_id"])
    assert len(llm.calls) == 1  # only the rewrite
    assert (last(events)["code"], last(events)["message"]) == ("daily_cap", DAILY_CAP_MESSAGE)
    assert await ratelimit.daily_count(redis, "ws-llm", str(ws.id)) == 2  # never above the cap


async def test_one_global_cap_for_all_workspaces(
    app, db_client, db_session, settings, ws, make_client
):
    # 9C Q1: every workspace shares one Groq key
    set_limits(app, LLM_GLOBAL_DAILY_CAP=1)
    use_llm(app, *[ANSWER] * 3)
    await as_member(db_client, db_session, settings, ws)
    _, a = await ask(db_client, Q)
    other_ws = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, other_ws, [EXAM])
    await matching_off(db_session, other_ws)
    other = make_client()
    await as_member(other, db_session, settings, other_ws)
    _, b = await ask(other, Q)
    assert last(a)["answer_type"] == "answer"
    assert last(b)["code"] == "daily_cap"
    assert "used up" in last(b)["message"] and "verified answers still work" in last(b)["message"]


async def test_the_demo_has_its_own_smaller_cap(app, make_client, db_session, settings, demo):
    # 9C Q2
    set_limits(app, DEMO_DAILY_CAP=1)
    use_llm(app, *[ANSWER] * 3)
    client = make_client()
    guest = await make_guest(db_session, demo)
    await log_in(client, db_session, settings, guest)
    _, first = await ask(client, Q)
    _, second = await ask(client, Q)
    assert last(first)["answer_type"] == "answer"
    assert last(second)["code"] == "daily_cap"
    # 9E E4: kindly, and pointing to the Try-these buttons (they still answer at once)
    from app.services.rag.generation.answer_record import DEMO_CAP_MESSAGE

    assert last(second)["message"] == DEMO_CAP_MESSAGE
    assert "Try these" in DEMO_CAP_MESSAGE


async def test_a_college_workspace_keeps_its_own_cap_message(
    app, db_client, db_session, settings, ws
):
    from app.services.rag.generation.answer_record import DAILY_CAP_MESSAGE

    set_limits(app, DAILY_REQUEST_CAP=1)
    await as_member(db_client, db_session, settings, ws)
    use_llm(app, *[ANSWER] * 3)
    await ask(db_client, Q)
    _, second = await ask(db_client, Q)
    assert last(second)["message"] == DAILY_CAP_MESSAGE


async def test_two_requests_at_once_never_pass_the_cap(redis, ws):
    # 9C Q3: INCR-then-compare: of 10 parallel calls with 3 left, exactly 3 are allowed.
    import asyncio

    from app.services.ask_limits import WorkspaceQuota

    quota = WorkspaceQuota(redis, ws.id, 3, global_cap=100)
    results = await asyncio.gather(*(quota.try_consume() for _ in range(10)))
    assert sum(results) == 3
    assert await quota.used() == 3 and await quota.global_used() == 3


async def test_meta_says_how_many_questions_are_left(app, db_client, db_session, settings, ws):
    set_limits(app, MEMBER_ASK_PER_DAY=15)
    await as_member(db_client, db_session, settings, ws)
    use_llm(app, ANSWER, ANSWER)
    _, events = await ask(db_client, Q)
    assert events[0][1]["remaining_today"] == 14
    assert events[0][1]["daily_limit"] == 15  # 9C2 ST10
    _, events = await ask(db_client, Q)
    assert events[0][1]["remaining_today"] == 13


async def test_cap_is_per_workspace(app, db_client, db_session, settings, ws, make_client):
    set_limits(app, DAILY_REQUEST_CAP=1)
    use_llm(app, *[ANSWER] * 3)
    await as_member(db_client, db_session, settings, ws)
    _, a = await ask(db_client, Q)
    other_ws = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, other_ws, [EXAM])
    other = make_client()
    await as_member(other, db_session, settings, other_ws)
    _, b = await ask(other, Q)
    assert last(a)["answer_type"] == last(b)["answer_type"] == "answer"


# --- the daily counter ---------------------------------------------------------------------

IST_LATE = dt.datetime(2026, 12, 16, 18, 29, 50, tzinfo=dt.UTC)  # 23:59:50 in Kolkata


def test_days_change_at_midnight_in_kolkata():
    assert ratelimit.kolkata_day(IST_LATE) == "2026-12-16"
    assert ratelimit.kolkata_day(IST_LATE + dt.timedelta(seconds=10)) == "2026-12-17"
    assert ratelimit.seconds_until_kolkata_midnight(IST_LATE) == 10


async def test_daily_counter_starts_again_the_next_day(redis):
    for _ in range(2):
        await ratelimit.hit_daily(redis, "t", "ip", 2, now=IST_LATE)
    with pytest.raises(ratelimit.RateLimited) as info:
        await ratelimit.hit_daily(redis, "t", "ip", 2, now=IST_LATE)
    assert info.value.retry_after == 10
    await ratelimit.hit_daily(redis, "t", "ip", 2, now=IST_LATE + dt.timedelta(seconds=11))


async def test_daily_keys_hold_no_raw_identifiers(redis):
    await ratelimit.hit_daily(redis, "ask-guest-day", "203.0.113.9", 5)
    keys = await redis.keys("rl:*")
    assert keys and all("203.0.113.9" not in k for k in keys)
    ttls = [await redis.ttl(k) for k in keys]
    assert all(0 < t <= 2 * 86400 for t in ttls)


# --- 9G TR2: both daily-cap paths obey "verified matching off" --------------------------------


async def test_cap_reached_with_matching_off_serves_no_verified_answer(
    app, db_client, db_session, settings, ws
):
    await add_verified(db_session, ws)  # matching is off in this module's workspace
    set_limits(app, DAILY_REQUEST_CAP=0)
    await as_member(db_client, db_session, settings, ws)
    _, events = await ask(db_client, Q)
    assert (last(events)["answer_type"], last(events)["code"]) == ("error", "daily_cap")


@pytest.mark.parametrize("matching", [False, True])
async def test_cap_reached_during_the_search_obeys_matching(
    app, db_client, db_session, settings, ws, monkeypatch, matching
):
    # the second path: the cap was free when the question came in, gone when the LLM is due
    from sqlalchemy import update

    from app.models import FeatureFlag
    from app.services import ask_limits

    await add_verified(db_session, ws)
    if matching:
        await db_session.execute(
            update(FeatureFlag).where(FeatureFlag.workspace_id == ws.id).values(enabled=True)
        )

    async def not_yet(self) -> bool:
        return False

    monkeypatch.setattr(ask_limits.WorkspaceQuota, "reached", not_yet)
    set_limits(app, DAILY_REQUEST_CAP=0)
    await as_member(db_client, db_session, settings, ws)
    llm = use_llm(app, "x [S1].")
    _, events = await ask(db_client, Q)
    done = last(events)
    if matching:
        assert done["answer_type"] == "verified"
    else:
        assert (done["answer_type"], done["code"]) == ("error", "daily_cap")
    assert llm.calls == []


async def test_the_search_rewrite_counts_toward_the_quota(
    app, db_client, db_session, settings, ws, redis
):
    # 9G Q3: the D6 search rewrite is an LLM call too (only the follow-up rewrite was tested)
    from app.providers.chain import LLMChain
    from app.providers.fakes import FakeLLM

    set_limits(app, QUERY_REWRITE=True, QUERY_REWRITE_SKIP_CLEAN=False)
    set_limits(app, QUERY_REWRITE_ONLY_IF_UNSURE=False)
    rewriter = FakeLLM(['{"query": "DBMS exam date", "variants": []}'], provider="ollama")
    app.state.search_rewrite_chain = LLMChain([rewriter], retries=0, backoff_seconds=0)
    await as_member(db_client, db_session, settings, ws)
    use_llm(app, ANSWER)
    await ask(db_client, Q)
    assert len(rewriter.calls) == 1
    assert await ratelimit.daily_count(redis, "ws-llm", str(ws.id)) == 2  # rewrite + answer


async def test_the_follow_up_rewrite_asks_for_low_reasoning(
    app, db_client, db_session, settings, ws
):
    # 9G Q3: gpt-oss spent all 120 tokens "thinking" and returned nothing without it
    from app.providers.fakes import FakeLLM
    from tests.ask_helpers import use_llms

    class Spy(FakeLLM):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.options: list[dict] = []

        async def complete(self, messages, **options):
            self.options.append(options)
            return await super().complete(messages, **options)

    spy = Spy([ANSWER, "When is the DBMS exam?", ANSWER], provider="groq")
    use_llms(app, spy)
    await as_member(db_client, db_session, settings, ws)
    _, first = await ask(db_client, Q)
    await ask(db_client, "and again?", conversation_id=last(first)["conversation_id"])
    assert [o.get("reasoning_effort") for o in spy.options] == ["low"]  # the one rewrite


async def test_the_follow_up_rewrite_gets_its_short_timeout(
    app, db_client, db_session, settings, ws
):
    # 9G AN4: the rewrite's own timeout reaches the provider (a slow rewrite must not hold the
    # spinner for the full answer timeout)
    from app.providers.fakes import FakeLLM
    from tests.ask_helpers import use_llms

    class Spy(FakeLLM):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.options: list[dict] = []

        async def complete(self, messages, **options):
            self.options.append(options)
            return await super().complete(messages, **options)

    set_limits(app, REWRITE_TIMEOUT_SECONDS=7.5)
    spy = Spy([ANSWER, "When is the DBMS exam?", ANSWER], provider="groq")
    use_llms(app, spy)
    await as_member(db_client, db_session, settings, ws)
    _, first = await ask(db_client, Q)
    await ask(db_client, "and again?", conversation_id=last(first)["conversation_id"])
    assert [o.get("timeout") for o in spy.options] == [7.5]
