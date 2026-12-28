import math

import pytest

from app.providers.base import EmailMessage, LLMError
from app.providers.fakes import DEFAULT_FAKE_ANSWER, FakeEmailSender, FakeEmbedder, FakeLLM

MESSAGES = [{"role": "user", "content": "When is the DBMS exam?"}]


async def test_fake_llm_returns_queued_replies_in_order_then_default():
    llm = FakeLLM(["first", "second"])
    assert (await llm.complete(MESSAGES)).text == "first"
    assert (await llm.complete(MESSAGES)).text == "second"
    result = await llm.complete(MESSAGES)
    assert result.text == DEFAULT_FAKE_ANSWER
    assert (result.provider, result.model) == ("fake", "fake-chat")
    assert len(llm.calls) == 3 and llm.calls[0] == MESSAGES


async def test_fake_llm_streams_in_pieces_that_join_to_the_reply():
    llm = FakeLLM(["NOT_FOUND"], stream_chunk_size=3)
    pieces = [p async for p in llm.stream(MESSAGES)]
    assert pieces == ["NOT", "_FO", "UND"]  # split mid-word, as real streams can be
    assert "".join(pieces) == "NOT_FOUND"


async def test_fake_llm_can_fail_first_calls():
    llm = FakeLLM(["ok"], fail_times=1)
    with pytest.raises(LLMError):
        await llm.complete(MESSAGES)
    assert (await llm.complete(MESSAGES)).text == "ok"


async def test_fake_llm_stream_can_fail():
    llm = FakeLLM(fail_times=1)
    with pytest.raises(LLMError):
        [p async for p in llm.stream(MESSAGES)]


def _cos(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


async def test_fake_embedder_is_deterministic_unit_length_1024():
    emb = FakeEmbedder()
    a1, a2 = await emb.embed(["DBMS exam date", "DBMS exam date"])
    assert a1 == a2
    assert len(a1) == 1024
    assert math.isclose(math.sqrt(sum(v * v for v in a1)), 1.0)
    assert emb.calls == [["DBMS exam date", "DBMS exam date"]]


async def test_fake_embedder_similar_texts_are_closer():
    emb = FakeEmbedder()
    q, near, far = await emb.embed(
        ["When is the DBMS exam?", "The DBMS exam is on Monday", "Hostel fee refund rules"]
    )
    assert _cos(q, near) > _cos(q, far)


async def test_fake_embedder_never_returns_a_zero_vector():
    (vec,) = await FakeEmbedder().embed(["?!"])
    assert any(vec)


async def test_fake_email_sender_keeps_messages():
    sender = FakeEmailSender()
    await sender.send(EmailMessage(to="a@x.edu", subject="Verify", text="link"))
    assert sender.sent_to("a@x.edu")[0].subject == "Verify"
    assert sender.sent_to("b@x.edu") == []


async def test_without_a_scripted_reply_a_rewrite_returns_the_question_unchanged():
    # 9F: like a real model for a question that is already standalone (rewrite prompt: "If
    # the follow-up is already standalone, return it unchanged"). Before, every later question
    # of a browser-test chat became "This is a fake answer [S1]." and was searched as such.
    from app.services.rag.generation.prompts import rewrite_messages

    llm = FakeLLM()
    messages = rewrite_messages(history="user: hi", question="tiger koala?")
    assert (await llm.complete(messages)).text == "tiger koala?"
    scripted = FakeLLM(["When is the DBMS exam?"])
    assert (await scripted.complete(messages)).text == "When is the DBMS exam?"
    assert (await llm.complete([{"role": "user", "content": "Hi"}])).text == DEFAULT_FAKE_ANSWER
