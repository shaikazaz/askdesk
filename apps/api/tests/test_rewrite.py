"""Follow-up rewrite (SPEC D3): standalone question, original on any error."""

import uuid

import pytest

from app.providers.chain import DataScope, LLMChain
from app.providers.fakes import FakeLLM
from app.services.rewrite import Turn, clean_reply, format_history, rewrite_question

PRIVATE = DataScope(workspace_id=uuid.uuid4(), is_public_demo=False)
HISTORY = [
    Turn("user", "When is the DBMS exam?"),
    Turn("assistant", "The DBMS exam is on 12 November [S1]."),
]


def chain(*clients) -> LLMChain:
    return LLMChain(clients, retries=0, backoff_seconds=0)


async def test_follow_up_is_rewritten():
    llm = FakeLLM(["When is the DBMS lab exam?"], provider="ollama")
    result = await rewrite_question(chain(llm), PRIVATE, HISTORY, "and the lab one?")
    assert (result.question, result.rewritten, result.used_llm) == (
        "When is the DBMS lab exam?",
        True,
        True,
    )
    user_prompt = llm.calls[0][1]["content"]
    assert "User: When is the DBMS exam?" in user_prompt
    assert "Assistant: The DBMS exam is on 12 November [S1]." in user_prompt
    assert "Follow-up question: and the lab one?" in user_prompt


async def test_first_question_needs_no_llm_call():
    llm = FakeLLM(["should not be used"], provider="ollama")
    result = await rewrite_question(chain(llm), PRIVATE, [], "When is the DBMS exam?")
    assert (result.question, result.rewritten, result.used_llm) == (
        "When is the DBMS exam?",
        False,
        False,
    )
    assert llm.calls == []


async def test_provider_failure_falls_back_to_the_original():
    llm = FakeLLM(provider="ollama", fail_times=5)
    result = await rewrite_question(chain(llm), PRIVATE, HISTORY, "and the lab one?")
    assert (result.question, result.rewritten) == ("and the lab one?", False)


async def test_no_allowed_provider_falls_back_to_the_original():
    gemini = FakeLLM(["leak"], provider="gemini")  # private workspace: Gemini is not allowed
    result = await rewrite_question(chain(gemini), PRIVATE, HISTORY, "and the lab one?")
    assert result.question == "and the lab one?"
    assert gemini.calls == []


@pytest.mark.parametrize("reply", ["", "   \n ", "NOT_FOUND", "x" * 501])
async def test_unusable_replies_fall_back_to_the_original(reply):
    llm = FakeLLM([reply], provider="ollama")
    result = await rewrite_question(chain(llm), PRIVATE, HISTORY, "and the lab one?")
    assert (result.question, result.rewritten) == ("and the lab one?", False)


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ('"When is the lab exam?"', "When is the lab exam?"),
        ("Standalone question: When is the lab exam?", "When is the lab exam?"),
        ("When is the lab exam?\nThe user asks about the lab.", "When is the lab exam?"),
        ("**When is the lab exam?**", "When is the lab exam?"),
    ],
)
def test_reply_cleaning(reply, expected):
    assert clean_reply(reply) == expected


def test_history_keeps_the_last_messages_and_shortens_long_ones():
    turns = [Turn("user", f"q{i}") for i in range(10)] + [Turn("assistant", "word " * 200)]
    text = format_history(turns, limit=3)
    assert text.splitlines()[0] == "User: q8"
    assert text.splitlines()[-1].endswith(" ...")
    assert len(text.splitlines()[-1]) < 420


async def test_unchanged_question_is_not_marked_rewritten():
    llm = FakeLLM(["When is the DBMS exam?"], provider="ollama")
    result = await rewrite_question(chain(llm), PRIVATE, HISTORY, "When is the DBMS exam?")
    assert result.rewritten is False
