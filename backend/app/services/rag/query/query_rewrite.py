"""Query rewrite for search (SPEC D6): an LLM turns a messy question into a clean search
query and 2-3 variants: "attendance kitna chahiye exam likhne ke liye?" ->
"minimum attendance required to write exams", "attendance criteria for exam eligibility".
All of them are searched and the rankings merged with RRF (services/rag/retrieval/retrieve.py).

- Skipped for short clean questions (every word known to the documents, no Hinglish, no
  typo, no glossary term): they gain little and each rewrite costs a request.
- Any error (provider down, timeout, odd reply) -> no rewrite: the original question is
  always searched anyway. A PrivacyRuleViolation is a bug and is never swallowed.
- Groq when it is set up (its own model, SEARCH_REWRITE_GROQ_MODEL, so answers keep their
  daily quota), else Ollama. Never Gemini for private workspaces (the chain's privacy rule).
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core.logging import get_logger
from app.providers.chain import DataScope, LLMChain, PrivacyRuleViolation
from app.services.rag.generation.prompts import load_prompt

log = get_logger("app.services.rag.query.query_rewrite")

SEARCH_REWRITE_PROMPT_VERSION = "search-rewrite-v1"
MAX_VARIANTS = 3
MAX_QUERY_CHARS = 300
MAX_CLEAN_WORDS = 12
_JSON = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(frozen=True)
class SearchRewrite:
    query: str
    variants: list[str] = field(default_factory=list)

    def queries(self, original: str) -> list[str]:
        """The new texts to search: query first, no repeats, never the original."""
        out: list[str] = []
        seen = {" ".join(original.lower().split())}
        for text in [self.query, *self.variants]:
            key = " ".join(text.lower().split())
            if key and key not in seen:
                seen.add(key)
                out.append(text)
        return out


def parse_rewrite(reply: str) -> SearchRewrite | None:
    """The JSON object in the reply, or None if there is no usable one."""
    match = _JSON.search(reply or "")
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    query = data.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS:
        return None
    raw_variants = data.get("variants") or []
    if not isinstance(raw_variants, list):
        raw_variants = []
    variants = [
        " ".join(v.split())
        for v in raw_variants
        if isinstance(v, str) and v.strip() and len(v) <= MAX_QUERY_CHARS
    ][:MAX_VARIANTS]
    return SearchRewrite(" ".join(query.split()), variants)


def is_clean(question: str, *, unknown: Sequence[str], changed: bool) -> bool:
    """Short, every word known to the documents, nothing corrected or expanded."""
    return not unknown and not changed and len(question.split()) <= MAX_CLEAN_WORDS


async def rewrite_for_search(
    chain: LLMChain, scope: DataScope, question: str, *, notes: Sequence[str] = ()
) -> SearchRewrite | None:
    messages = load_prompt(SEARCH_REWRITE_PROMPT_VERSION).messages(
        question=question, notes="; ".join(notes) if notes else "none"
    )
    try:
        result = await chain.complete(
            messages, scope=scope, temperature=0.0, max_tokens=300, reasoning_effort="none"
        )
    except PrivacyRuleViolation:
        raise
    except Exception as exc:  # SPEC D6: any error -> the original question only
        log.warning("search_rewrite_failed", error=type(exc).__name__)
        return None
    rewrite = parse_rewrite(result.text)
    if rewrite is None:
        log.info("search_rewrite_unusable_reply")
    return rewrite
