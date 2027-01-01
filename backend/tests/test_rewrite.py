"""Follow-up rewrite (SPEC D3): standalone question, original on any error."""

import uuid

import pytest

from app.providers.chain import DataScope, LLMChain
from app.providers.fakes import FakeLLM
from app.services.rag.query.rewrite import (
    Turn,
    clean_reply,
    format_history,
    rewrite_question,
    stands_alone,
)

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


# --- D91: a rewrite may only add what the follow-up points at -------------------------------

EVENTS = "Which activities does the Music Club plan in the first two months of 2027? Sort by date."
WEEKDAYS = "Are there dates where the printed weekday does not match the real calendar?"


async def test_the_previous_question_is_never_answered_again():
    """24 Dec 2026: the small model returned the question before this one, word for word."""
    llm = FakeLLM([EVENTS], provider="ollama")
    history = [Turn("user", EVENTS), Turn("assistant", "- Song evening: 01.01.2027 [S1]")]
    result = await rewrite_question(chain(llm), PRIVATE, history, WEEKDAYS)
    assert (result.question, result.rewritten) == (WEEKDAYS, False)


@pytest.mark.parametrize(
    ("question", "reply"),
    [
        # what the document must not change was lost
        (
            "The CLA-2 date is 29 April 2026. Is it right? Do not change the printed date.",
            "What is the CLA-2 date?",
        ),
        ("Is 12 March 2027 a holiday?", "Is 12 March 2026 a holiday?"),  # another year
        ("What is the fee for a duplicate ID card?", "When is the convocation?"),
        ("and the hostel fee?", "When is the DBMS exam?"),
        ("Where is the ceremony office?", "Where is the library office?"),
    ],
)
async def test_a_rewrite_that_loses_the_question_is_refused(question, reply):
    result = await rewrite_question(
        chain(FakeLLM([reply], provider="ollama")), PRIVATE, HISTORY, question
    )
    assert (result.question, result.rewritten) == (question, False)


@pytest.mark.parametrize(
    ("question", "reply"),
    [
        ("and for the even semester?", "When is the DBMS exam for the even semester?"),
        ("Who signs it?", "Who signs the DBMS exam form?"),
        ("What about physics?", "When is the physics exam?"),
        ("aur lab ka?", "When is the DBMS lab exam?"),
        ("Why?", "Why is the DBMS exam on 12 November?"),
    ],
)
async def test_real_follow_ups_are_still_filled_in(question, reply):
    result = await rewrite_question(
        chain(FakeLLM([reply], provider="ollama")), PRIVATE, HISTORY, question
    )
    assert (result.question, result.rewritten) == (reply, True)


async def test_a_question_that_stands_alone_keeps_the_students_own_words():
    question = "Compare the feedback period and the exam registration. Give all dates."
    reply = "Give all dates of the feedback period and the exam registration, compare."
    result = await rewrite_question(
        chain(FakeLLM([reply], provider="ollama")), PRIVATE, HISTORY, question
    )
    assert (result.question, result.rewritten) == (question, False)


@pytest.mark.parametrize(
    ("question", "alone"),
    [
        ("When do the odd semester classes start and when is their last day?", True),
        ("List all events of the Department of Physics in October 2026", True),
        ("What is the fine for a lost library book?", True),
        ("and the lab exam dates for second year students?", False),
        ("What about the exam dates for second year students?", False),
        ("Is it the same for second year lab exam students?", False),
        ("Who signs it?", False),
        ("When is the last day?", False),  # of what?
        ("Why?", False),
        ("", False),
    ],
)
def test_a_complete_question_needs_no_rewrite(question, alone):
    assert stands_alone(question) is alone
