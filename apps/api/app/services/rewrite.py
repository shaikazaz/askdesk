"""Follow-up rewrite (SPEC D3): "and the lab exam?" -> "When is the DBMS lab exam?".

Only runs when the conversation has earlier messages. Any failure (all providers down, an
empty, too long or odd reply) falls back to the original question, so a rewrite problem
never blocks an answer. The privacy rule still applies: the chain is called with the
workspace's DataScope. A PrivacyRuleViolation is a bug and is never swallowed.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from app.core.logging import get_logger
from app.ingest.pii import mask_personal_data
from app.providers.chain import DataScope, LLMChain, PrivacyRuleViolation
from app.services.prompts import NOT_FOUND, rewrite_messages

log = get_logger("app.services.rewrite")

MAX_HISTORY_CHARS = 400  # per earlier message
MAX_REWRITE_CHARS = 500
_PREFIXES = ("standalone question:", "question:", "rewritten question:")
_QUOTES = "\"'`*\u201c\u201d\u2018\u2019 "  # straight and curly quotes, Markdown bold


@dataclass(frozen=True)
class Turn:
    role: str  # "user" | "assistant"
    content: str


@dataclass(frozen=True)
class Rewrite:
    question: str
    rewritten: bool  # False = the original question is used
    used_llm: bool


def format_history(turns: Sequence[Turn], limit: int) -> str:
    lines = []
    for turn in list(turns)[-limit:]:
        who = "User" if turn.role == "user" else "Assistant"
        # SPEC I4: history goes to the LLM on every follow-up; phone numbers and emails never
        # leave the server (roll numbers are masked by the caller, which knows the pattern).
        text = mask_personal_data(" ".join(turn.content.split()))
        if len(text) > MAX_HISTORY_CHARS:
            text = text[:MAX_HISTORY_CHARS] + " ..."
        lines.append(f"{who}: {text}")
    return "\n".join(lines)


def clean_reply(reply: str) -> str | None:
    lines = [x.strip() for x in reply.strip().splitlines() if x.strip()]
    if not lines:
        return None
    text = lines[0]
    for prefix in _PREFIXES:
        if text.lower().startswith(prefix):
            text = text[len(prefix) :].strip()
    text = text.strip(_QUOTES).strip()
    if not text or NOT_FOUND in text.upper() or len(text) > MAX_REWRITE_CHARS:
        return None
    return text


async def rewrite_question(
    chain: LLMChain,
    scope: DataScope,
    history: Sequence[Turn],
    question: str,
    *,
    history_limit: int = 6,
    timeout_seconds: float | None = None,
) -> Rewrite:
    if not history:
        return Rewrite(question, rewritten=False, used_llm=False)
    messages = rewrite_messages(history=format_history(history, history_limit), question=question)
    try:
        # 9C Q3: "low" reasoning, or gpt-oss may spend all 120 tokens thinking and return
        # nothing (an empty reply falls back to the original question below).
        result = await chain.complete(
            messages,
            scope=scope,
            temperature=0.0,
            max_tokens=120,
            reasoning_effort="low",
            timeout=timeout_seconds,  # 9C2 AN4: short; on timeout the original question is used
        )
    except PrivacyRuleViolation:
        raise
    except Exception as exc:  # SPEC D3: any error -> the original question
        log.warning("rewrite_failed", error=type(exc).__name__)
        return Rewrite(question, rewritten=False, used_llm=True)
    cleaned = clean_reply(result.text)
    if cleaned is None:
        log.info("rewrite_unusable_reply")
        return Rewrite(question, rewritten=False, used_llm=True)
    return Rewrite(cleaned, rewritten=cleaned != question, used_llm=True)
