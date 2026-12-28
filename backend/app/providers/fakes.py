"""Offline fakes for tests. The app refuses them when ENV=production (see providers.factory)."""

import hashlib
import math
import re
from collections.abc import AsyncIterator, Sequence

from app.providers.base import ChatMessage, EmailMessage, LLMError, LLMResult, LLMUsage

DEFAULT_FAKE_ANSWER = "This is a fake answer [S1]."
_FOLLOW_UP = re.compile(r"^Follow-up question: (.+)$", re.MULTILINE)
_WORD = re.compile(r"[a-z0-9]+")


_SOURCE = re.compile(r"^\[S(\d+)\] .*\n((?:(?!\[S\d+\] |</sources>).*\n?)*)", re.MULTILINE)


def _default_answer(messages: Sequence[ChatMessage]) -> str:
    """Cites the first source without a table: the answer check refuses a sentence about a
    table that gives no value of it (D91), and this one never does."""
    text = messages[-1]["content"] if messages else ""
    plain = next((m[1] for m in _SOURCE.finditer(text) if "S. No.: " not in m[2]), "1")
    return DEFAULT_FAKE_ANSWER.replace("[S1]", f"[S{plain}]")


class FakeLLM:
    """Returns queued replies in order (or a default reply) and records every call.

    - responses: replies to return, one per call.
    - stream_chunk_size: how many characters each streamed piece has.
    - fail_times: the first N calls raise LLMError (to test retries and fallback).
    - error: every call raises it (a daily limit, a timeout, ...).
    - fail_after_pieces: a stream raises LLMError after sending this many pieces.
    - cut_first: the first stream reports that it hit max_tokens.
    - provider: the name it reports (tests use "gemini" to check the privacy rule).
    """

    def __init__(
        self,
        responses: Sequence[str] = (),
        *,
        model: str = "fake-chat",
        provider: str = "fake",
        stream_chunk_size: int = 4,
        fail_times: int = 0,
        fail_after_pieces: int | None = None,
        cut_first: bool = False,
        error: LLMError | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self._fail_after_pieces = fail_after_pieces
        self._responses = list(responses)
        self._chunk = max(1, stream_chunk_size)
        self._fail_times = fail_times
        self._cut_first = cut_first
        self._error = error
        self.calls: list[list[ChatMessage]] = []
        self.stream_options: list[dict] = []  # of each stream call

    def _next_reply(self, messages: Sequence[ChatMessage]) -> str:
        self.calls.append(list(messages))
        if self._error is not None:
            raise self._error
        if self._fail_times > 0:
            self._fail_times -= 1
            raise LLMError("fake provider failure")
        if self._responses:
            return self._responses.pop(0)
        # 9F: a rewrite request without a scripted reply gets the question back unchanged,
        # like a real model for a standalone question (the rewrite prompt asks for that)
        follow_up = _FOLLOW_UP.search(messages[-1]["content"]) if messages else None
        return follow_up.group(1).strip() if follow_up else _default_answer(messages)

    async def complete(self, messages: Sequence[ChatMessage], **options) -> LLMResult:
        text = self._next_reply(messages)
        prompt_words = sum(len(m["content"].split()) for m in messages)
        return LLMResult(
            text=text,
            provider=self.provider,
            model=self.model,
            prompt_tokens=prompt_words,
            completion_tokens=len(text.split()),
        )

    async def stream(self, messages: Sequence[ChatMessage], **options) -> AsyncIterator[str]:
        text = self._next_reply(messages)
        self.stream_options.append(options)
        for index, start in enumerate(range(0, len(text), self._chunk)):
            if self._fail_after_pieces is not None and index >= self._fail_after_pieces:
                raise LLMError("fake stream broke")
            yield text[start : start + self._chunk]
        on_usage = options.get("on_usage")
        if on_usage:
            prompt_words = sum(len(m["content"].split()) for m in messages)
            cut = self._cut_first and len(self.stream_options) == 1
            on_usage(LLMUsage(prompt_words, len(text.split()), cut))


class FakeEmbedder:
    """Deterministic bag-of-words vectors: texts that share words get similar vectors.

    Each word is hashed (stable across processes) into one of `dim` slots; the vector is
    then scaled to length 1, so cosine similarity behaves like real embeddings.
    """

    def __init__(self, dim: int = 1024) -> None:
        self.dim = dim
        self.calls: list[list[str]] = []

    def vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        words = _WORD.findall(text.lower())
        if not words:
            vec[0] = 1.0  # never return a zero vector: cosine distance would be undefined
            return vec
        for word in words:
            digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
            vec[int.from_bytes(digest, "big") % self.dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vec))
        return [v / norm for v in vec]

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [self.vector(t) for t in texts]


class FakeEmailSender:
    """Keeps sent emails in memory instead of sending them."""

    def __init__(self) -> None:
        self.outbox: list[EmailMessage] = []

    async def send(self, message: EmailMessage, *, escalation_id: str | None = None) -> bool:
        self.outbox.append(message)
        return True  # "sent" at once

    def sent_to(self, address: str) -> list[EmailMessage]:
        return [m for m in self.outbox if m.to == address]
