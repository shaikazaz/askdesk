"""Follow-up rewrite (SPEC D3): "and the lab exam?" -> "When is the DBMS lab exam?".

Only runs when the conversation has earlier messages and the question may point back at them
(services/rag/generation/answer.py asks `stands_alone` first): a complete question costs no AI call.
Any failure (all providers down, an empty, too long or odd reply) falls back to the original
question, so a rewrite problem never blocks an answer. The privacy rule still applies: the chain
is called with the workspace's DataScope. A PrivacyRuleViolation is a bug and is never swallowed.

D91: a rewrite may only ADD what the follow-up points at. On 24 Dec 2026 a small model returned
the PREVIOUS question instead, and the student got the previous answer again. So the reply is
compared with the new question (`keeps_the_question`); if it lost something, the student's own
words are used.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.logging import get_logger
from app.providers.chain import DataScope, LLMChain, PrivacyRuleViolation
from app.services.rag.generation.prompts import NOT_FOUND, rewrite_messages
from app.services.rag.preprocessing.pii import mask_personal_data

log = get_logger("app.services.rag.query.rewrite")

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


# words that carry no topic; whatever the follow-up points at replaces them
_EMPTY_TEXT = """
    a about also am an and are as at be been but by can could did do does else for from get give
    had has have how i if in into is it its just kindly let list many may me might more much my
    no not now of ok okay on one ones only or other our out please same say shall she he should
    show so some tell than thank thanks that the their them then there these they this those to
    again too us was we were what whats when where which while who whom whose why will with would
    yes you your aur bhi hai ka kab kaun ke ki kya ko kyu kyun mein se toh wala wale wali woh
    """
_EMPTY = frozenset(_EMPTY_TEXT.split())
KEPT = 0.8  # of the topic words; a question with fewer than five must keep them all


def _topic(text: str) -> set[str]:
    """The words that carry the topic, by their first letters: "dates" and "date" are one."""
    words = re.findall(r"\w+", text.lower().replace("'", "").replace("\u2019", ""))
    return {w if w.isdigit() else w[:5] for w in words if w not in _EMPTY}


# words that point at something said before
_POINTS_BACK_WORDS = (
    "it its they them their he him his she her this that these those same above previous earlier "
    "former latter other others another else one ones there then too also instead "
    "uska uske uski iska iske iski unka unke woh wahi yeh"
)
_POINTS_BACK = frozenset(_POINTS_BACK_WORDS.split())
_GOES_ON = re.compile(
    r"^\W*(?:and|also|but|or|so|then|what about|how about|what if|why|aur|toh)\b", re.I
)
COMPLETE = 4  # topic words that make a question complete


def stands_alone(question: str) -> bool:
    """Is the question complete without the chat? It has enough topic words of its own before
    any word that could point back: in "when do the odd semester classes start and when is
    their last day", "their" means the classes. When unsure, the answer is no."""
    if _GOES_ON.match(question):
        return False
    before = []
    for word in re.findall(r"\w+", question.lower()):
        if word in _POINTS_BACK:
            break
        before.append(word)
    return len(_topic(" ".join(before))) >= COMPLETE


def keeps_the_question(question: str, rewritten: str, earlier: Sequence[str]) -> bool:
    """Is the rewrite still this question? It must keep the question's topic words and every
    number, and must not be an earlier question instead of this one."""
    asked, new = _topic(question), _topic(rewritten)
    lost = asked - new
    if {w for w in lost if w.isdigit()}:
        return False
    if len(lost) > int(len(asked) * (1 - KEPT) + 1e-9):
        return False
    return not (lost and any(_topic(e) == new for e in earlier))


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


_SEMESTER = re.compile(r"\b(odd|even)\b", re.I)
_SEMESTER_WORDS = frozenset(("odd", "even", "sem", "semes", "about"))


def other_semester(question: str, history: Sequence[Turn]) -> str | None:
    """D95: "and in the even semester?" after a question about the odd one: the same question
    with the other word. No AI is needed for that, and a small one gets it wrong."""
    named = {m.lower() for m in _SEMESTER.findall(question)}
    if len(named) != 1 or not _topic(question) <= _SEMESTER_WORDS:
        return None
    (semester,) = named
    for turn in reversed(history):
        if turn.role != "user" or not _topic(turn.content) - _SEMESTER_WORDS:
            continue
        before = {m.lower() for m in _SEMESTER.findall(turn.content)}
        if len(before) == 1:
            return _SEMESTER.sub(semester, turn.content)
        if not before and not re.search(r"\bsem", turn.content, re.I):
            return f"{turn.content.rstrip(' ?.!')} for the {semester} semester?"
        return None
    return None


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
    if same := other_semester(question, history):
        return Rewrite(same, rewritten=True, used_llm=False)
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
    earlier = [t.content for t in history if t.role == "user"]
    if not keeps_the_question(question, cleaned, earlier):
        log.warning("rewrite_changed_the_question")  # no text: it may be personal
        return Rewrite(question, rewritten=False, used_llm=True)
    if _topic(cleaned) <= _topic(question):
        # nothing was added, so the question stood alone: the student's own words are better
        return Rewrite(question, rewritten=False, used_llm=True)
    return Rewrite(cleaned, rewritten=cleaned != question, used_llm=True)
