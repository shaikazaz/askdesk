"""SPEC D6: an LLM rewrites a messy question into a clean search query + 2-3 variants."""

import json

import httpx
import pytest

from app.providers.chain import DataScope, LLMChain, PrivacyRuleViolation
from app.providers.factory import get_search_rewrite_chain
from app.providers.fakes import FakeLLM
from app.providers.openai_compat import OpenAICompatibleLLM
from app.services.authentication.permissions import Viewer
from app.services.rag.query.query_rewrite import (
    SearchRewrite,
    is_clean,
    parse_rewrite,
    rewrite_for_search,
)
from app.services.rag.query.vocabulary import refresh_vocabulary, unknown_words
from app.services.rag.retrieval.retrieve import retrieve
from tests.factories import make_workspace
from tests.search_helpers import EMBEDDER, make_doc_with_chunks

PRIVATE = DataScope(workspace_id="w", is_public_demo=False)
REPLY = json.dumps(
    {
        "query": "minimum attendance required to write exams",
        "variants": ["attendance criteria for exam eligibility", "attendance needed for exams"],
    }
)


def chain(*replies: str, **kw) -> tuple[LLMChain, FakeLLM]:
    llm = FakeLLM(list(replies), **kw)
    return LLMChain([llm], retries=0), llm


# --- parsing -----------------------------------------------------------------------------


def test_parse_a_json_reply_even_with_text_around_it():
    rewrite = parse_rewrite("Sure:\n```json\n" + REPLY + "\n```")
    assert rewrite == SearchRewrite(
        "minimum attendance required to write exams",
        ["attendance criteria for exam eligibility", "attendance needed for exams"],
    )


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "minimum attendance",  # no JSON
        "{not json}",
        '["a list"]',
        '{"variants": ["x"]}',  # no query
        '{"query": ""}',
        '{"query": 5}',
        json.dumps({"query": "x" * 301}),
    ],
)
def test_unusable_replies_give_no_rewrite(reply):
    assert parse_rewrite(reply) is None


def test_variants_are_capped_cleaned_and_bad_ones_dropped():
    reply = json.dumps({"query": "q", "variants": [" a  b ", 7, "", "c", "d", "e"]})
    assert parse_rewrite(reply).variants == ["a b", "c", "d"]
    assert parse_rewrite(json.dumps({"query": "q", "variants": "not a list"})).variants == []


def test_queries_skip_repeats_and_the_original():
    rewrite = SearchRewrite("Exam Dates", ["exam dates", "exam  timetable", "when are exams?"])
    assert rewrite.queries("When are exams?") == ["Exam Dates", "exam  timetable"]


def test_clean_rule():
    assert is_clean("When is the convocation?", unknown=[], changed=False)
    assert not is_clean("convacation kab hai", unknown=["convacation"], changed=False)
    assert not is_clean("OD claim deadline", unknown=[], changed=True)
    assert not is_clean(" ".join(["word"] * 13), unknown=[], changed=False)  # long


# --- calling the LLM ---------------------------------------------------------------------


async def test_rewrite_sends_the_question_as_data_and_reads_the_reply():
    rewrite_chain, llm = chain(REPLY)
    result = await rewrite_for_search(
        rewrite_chain, PRIVATE, "attendance kitna chahiye?", notes=["OD means on-duty"]
    )
    assert result.query == "minimum attendance required to write exams"
    system, user = llm.calls[0]
    assert "Do not answer the question" in system["content"]
    assert "Question: attendance kitna chahiye?" in user["content"]
    assert "OD means on-duty" in user["content"]


async def test_any_failure_means_no_rewrite():
    broken, _ = chain(fail_times=5)
    assert await rewrite_for_search(broken, PRIVATE, "q") is None
    odd, _ = chain("I think you mean the exam.")
    assert await rewrite_for_search(odd, PRIVATE, "q") is None


async def test_the_privacy_rule_is_never_swallowed():
    gemini = FakeLLM([REPLY], provider="gemini")
    with pytest.raises(PrivacyRuleViolation):
        # the chain removes Gemini for private data; _guard raises if one slips through
        class Leaky(LLMChain):
            def clients_for(self, scope):
                return [gemini]

        await rewrite_for_search(Leaky([gemini], retries=0), PRIVATE, "q")


def test_the_rewrite_chain_uses_groq_only_with_a_key(settings):
    no_key = settings.model_copy(
        update={"SEARCH_REWRITE_PROVIDERS": ["groq", "ollama"], "GROQ_API_KEY": None}
    )
    assert [c.provider for c in get_search_rewrite_chain(no_key).clients] == ["ollama"]
    from pydantic import SecretStr

    with_key = no_key.model_copy(update={"GROQ_API_KEY": SecretStr("k")})
    clients = get_search_rewrite_chain(with_key).clients
    assert [c.provider for c in clients] == ["groq", "ollama"]
    assert clients[0].model == settings.SEARCH_REWRITE_GROQ_MODEL


def test_the_env_example_placeholder_key_counts_as_no_key(settings):
    # 9F fresh-clone CI job: .env.example has GROQ_API_KEY=your-groq-api-key; the rewrite
    # chain took it for a key, the Groq builder refused it, and the app did not start.
    from pydantic import SecretStr

    example = settings.model_copy(
        update={
            "SEARCH_REWRITE_PROVIDERS": ["groq", "ollama"],
            "GROQ_API_KEY": SecretStr("your-groq-api-key"),
        }
    )
    assert [c.provider for c in get_search_rewrite_chain(example).clients] == ["ollama"]


def test_gemini_is_not_allowed_for_rewrites():
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(_env_file=None, SEARCH_REWRITE_PROVIDERS="gemini")  # type: ignore[call-arg]


def test_fake_rewrites_are_refused_in_production():
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="SEARCH_REWRITE_PROVIDERS"):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            ENV="production",
            LLM_PROVIDERS="groq",
            EMBED_PROVIDER="ollama",
            EMAIL_PROVIDER="smtp",
            SEARCH_REWRITE_PROVIDERS="fake",
        )


@pytest.mark.parametrize(
    ("model", "sent"), [("qwen/qwen3.8-27b", "none"), ("openai/gpt-oss-20b", "low")]
)
async def test_groq_gets_the_reasoning_setting(model, sent):
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": REPLY}}]})

    groq = OpenAICompatibleLLM(
        provider="groq", base_url="https://x", model=model, transport=httpx.MockTransport(handler)
    )
    await groq.complete([{"role": "user", "content": "q"}], reasoning_effort="none")
    assert bodies[0]["reasoning_effort"] == sent
    ollama = OpenAICompatibleLLM(
        provider="ollama", base_url="https://x", model="m", transport=httpx.MockTransport(handler)
    )
    await ollama.complete([{"role": "user", "content": "q"}], reasoning_effort="none")
    assert "reasoning_effort" not in bodies[1]


# --- in retrieval ------------------------------------------------------------------------

ATTENDANCE = "Students need a minimum attendance of 75 percent to write the end semester exams."


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [ATTENDANCE], title="Attendance Policy")
    await refresh_vocabulary(db_session, workspace.id)
    return workspace


def on(settings, **kw):
    """D6 is off by default (measured); these tests switch it on, rewriting up front."""
    return settings.model_copy(
        update={"QUERY_REWRITE": True, "QUERY_REWRITE_ONLY_IF_UNSURE": False, **kw}
    )


def recording(result: SearchRewrite | None):
    calls = []

    async def rewriter(question, notes):
        calls.append((question, notes))
        return result

    return rewriter, calls


async def test_retrieve_searches_the_rewritten_queries(db_session, settings, ws):
    settings = on(settings)
    rewriter, calls = recording(parse_rewrite(REPLY))
    viewer = Viewer(workspace_id=ws.id, role="member")
    found = await retrieve(
        db_session, viewer, "attendance kitna chahiye exam likhne ke liye?",
        settings=settings, embedder=EMBEDDER, rewriter=rewriter,
    )  # fmt: skip
    assert len(calls) == 1
    assert found.queries[1:] == [
        "minimum attendance required to write exams",
        "attendance criteria for exam eligibility",
        "attendance needed for exams",
    ]
    assert found.result.hits[0].chunk.content == ATTENDANCE and not found.rewrite_skipped


async def test_short_clean_questions_skip_the_rewrite(db_session, settings, ws):
    settings = on(settings)
    rewriter, calls = recording(parse_rewrite(REPLY))
    viewer = Viewer(workspace_id=ws.id, role="member")
    found = await retrieve(
        db_session, viewer, "minimum attendance for exams", settings=settings,
        embedder=EMBEDDER, rewriter=rewriter,
    )  # fmt: skip
    assert (
        calls == [] and found.rewrite_skipped and found.queries == ["minimum attendance for exams"]
    )
    every = settings.model_copy(update={"QUERY_REWRITE_SKIP_CLEAN": False})
    await retrieve(
        db_session, viewer, "minimum attendance for exams", settings=every,
        embedder=EMBEDDER, rewriter=rewriter,
    )  # fmt: skip
    assert len(calls) == 1


async def test_a_failed_rewrite_still_searches_the_question(db_session, settings, ws):
    settings = on(settings)
    rewriter, calls = recording(None)
    viewer = Viewer(workspace_id=ws.id, role="member")
    found = await retrieve(
        db_session, viewer, "attendence kitna chahiye", settings=settings, embedder=EMBEDDER,
        rewriter=rewriter,
    )  # fmt: skip
    assert len(calls) == 1 and found.rewrite is None
    assert found.result.hits[0].chunk.content == ATTENDANCE


async def test_rewrite_switched_off(db_session, settings, ws):
    assert settings.QUERY_REWRITE is False  # the default after measuring (DECISIONS D6)
    rewriter, calls = recording(parse_rewrite(REPLY))
    off = settings
    viewer = Viewer(workspace_id=ws.id, role="member")
    await retrieve(
        db_session, viewer, "attendance kitna chahiye", settings=off, embedder=EMBEDDER,
        rewriter=rewriter,
    )  # fmt: skip
    assert calls == []


async def test_unknown_words(db_session, ws):
    words = await unknown_words(db_session, ws.id, "Minimum attendences kab hai for the quidditch")
    assert words == ["quidditch"]  # "attendences" has a known stem; Hinglish and stop words out


async def test_unsure_mode_rewrites_only_after_an_unsure_first_search(db_session, settings, ws):
    rewriter, calls = recording(parse_rewrite(REPLY))
    viewer = Viewer(workspace_id=ws.id, role="member")
    sure = settings.model_copy(
        update={"QUERY_REWRITE": True, "QUERY_REWRITE_ONLY_IF_UNSURE": True,
                "QUERY_REWRITE_UNSURE_BELOW": 0.0}
    )  # fmt: skip
    found = await retrieve(
        db_session, viewer, "attendance kitna chahiye", settings=sure, embedder=EMBEDDER,
        rewriter=rewriter,
    )  # fmt: skip
    assert calls == [] and found.rewrite_skipped  # the first search was sure enough
    unsure = sure.model_copy(update={"QUERY_REWRITE_UNSURE_BELOW": 1.0})
    found = await retrieve(
        db_session, viewer, "attendance kitna chahiye", settings=unsure, embedder=EMBEDDER,
        rewriter=rewriter,
    )  # fmt: skip
    assert len(calls) == 1
    assert "minimum attendance required to write exams" in found.queries
    assert found.result.hits[0].chunk.content == ATTENDANCE


def test_rewritten_queries_weigh_less_in_the_merge():
    from app.services.rag.retrieval.search import SearchHit, SearchResult, merge_results

    class C:
        def __init__(self, i):
            self.id = i

    def result(*ids):
        hits = [SearchHit(C(i), None, 0, None, None, None) for i in ids]  # type: ignore[arg-type]
        return SearchResult(hits=hits, candidates=hits, vector_count=len(hits),
                            keyword_count=0, best_similarity=None)  # fmt: skip

    original, rewritten = result("a", "b"), result("b", "a")
    equal = merge_results([original, rewritten], k=60, top_n=8)
    assert [h.chunk.id for h in equal.candidates] == ["a", "b"]  # a tie: best rank first
    light = merge_results([original, rewritten], k=60, top_n=8, weights=[1, 0.3])
    assert [h.chunk.id for h in light.candidates] == ["a", "b"]  # the original's order wins
    heavy = merge_results([original, rewritten, result("b")], k=60, top_n=8)
    assert [h.chunk.id for h in heavy.candidates] == ["b", "a"]
