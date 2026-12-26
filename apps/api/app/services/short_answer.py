"""The first try for a small local model: few sources and a short prompt (DECISIONS D93).

A 3B model that reads 18 pieces and 14 rules gets lost: it said "not found" with the rule in
front of it, or wrote only source markers. With the five best pieces and a short prompt the
same model is right twice as often and answers in 4 seconds, not 20. So it is asked that way
first. The reply must pass the same checks as every other answer (services/grounding.py); if
it does not, the usual way with more sources goes on. Larger models never come here.

Comparing numbers is done by code: "72% is less than 75%" goes into the prompt as a note."""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.core.logging import get_logger
from app.providers.base import ChatMessage, LLMResult
from app.providers.chain import AllProvidersFailed, DataScope, LLMChain
from app.services.citations import check_citations, looks_not_found
from app.services.context import Context, Source, build_context
from app.services.evidence import Evidence
from app.services.focus import named_documents, question_parts
from app.services.grounding import (
    cite_quotes,
    question_counts,
    split_sentences,
    without_false_missing,
)
from app.services.prompts import NOT_FOUND, format_notes, load_prompt
from app.services.proof import with_proof
from app.services.quoted_rule import right_doer, right_ending, right_line, rule_for, second_way
from app.services.reading import is_summary_question
from app.services.retrieve import Retrieval
from app.services.search import SearchHit
from app.services.verdict import cite_the_limit, rule_instead, unsound

log = get_logger("app.services.short_answer")

PROMPT_VERSION = "short-v1"
SOURCES = 5
TOKENS = 2600
MAX_TOKENS = 300
RULE_SOURCES, ALL_SOURCES, RULE_TOKENS = 14, 60, 30000  # read by code: more than the AI gets
MAX_NOTES = 4

_YES_NO = re.compile(
    r"^\W*(?:can|could|may|must|should|shall|will|would|is|are|am|was|were|do|does|did|has|have|"
    r"kya)\b|\bsakt[aei]\b",
    re.I,
)
_ASKS_VALUE = re.compile(
    r"\b(?:what|which|who|whom|when|where|why|how|kitn[aei]|kab|kaun|kaise|kyun|kahan)\b", re.I
)
# "list all ...", "every holiday": needs more than five pieces
_ALL = re.compile(r"\b(?:list|all|every|each|compare|comparison|timeline|sab|saare)\b", re.I)
_PERCENT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*(?:%|percent\b|per\s*cent\b)", re.I)
_GPA = re.compile(
    r"\b[cs]?gpa\s*(?:of|is|=|:)?\s*(\d{1,2}(?:\.\d+)?)|(\d{1,2}(?:\.\d+)?)\s*[cs]?gpa\b", re.I
)
_AT_LEAST = re.compile(
    r"\b(?:minimum|at\s+least)(?:\s+of)?\s+(\d{1,3}(?:\.\d+)?)\s*%\s*(?:of\s+)?attendance", re.I
)
_MISS = re.compile(r"\b(?:miss\w*|bunk\w*|skip\w*|leaves?|absent|chhod\w*)\b", re.I)


@dataclass(frozen=True)
class Short:
    text: str
    sources: dict[int, Source]
    reply: LLMResult
    messages: list[ChatMessage]


def is_yes_no(question: str) -> bool:
    return bool(_YES_NO.search(question)) and not _ASKS_VALUE.search(question)


def fits(question: str, found: Retrieval, evidence: Evidence) -> bool:
    """One plain question. A list, a comparison, a summary, several parts, or table rows that
    code has found need the usual way."""
    rows = evidence.rows or evidence.differences or (evidence.plan and evidence.plan.facts)
    return not (
        rows
        or found.catalog_text
        or len(evidence.needs) > 1
        or len(question_parts(question)) > 1
        or is_summary_question(question)
        or _ALL.search(question)
    )


def of_named_documents(question: str, ranked: Sequence[SearchHit]) -> list[SearchHit]:
    """D97: "Which office owns the Code of Conduct?" was answered from a calendar that stood
    among the five pieces. A question that names a document is first asked of that one."""
    named = set(
        named_documents(question, {h.document.id: h.document.title for h in ranked}.items())
    )
    return [h for h in ranked if h.document.id in named] or list(ranked)


_LIMIT = re.compile(
    r"\b(?:minimum|maximum|at\s+least|at\s+most|up\s*to|exceed\w*|below|above|beyond|less|more|"
    r"not\s+more|within|limit\w*)\b",
    re.I,
)
_AROUND = 45  # characters before a number in which its limit word stands


def _values(pattern: re.Pattern, text: str, limits: bool = False) -> list[float]:
    """limits: only numbers a rule sets as a limit ("a minimum of 75%")."""
    return [
        float(next(g for g in m.groups() if g))
        for m in pattern.finditer(text)
        if not limits or _LIMIT.search(text[max(0, m.start() - _AROUND) : m.start()])
    ]


def number_notes(question: str, sources: Sequence[Source]) -> list[str]:
    """The numbers of the question beside those of the sources, compared by code."""
    notes: list[str] = []
    text = "\n".join(s.content for s in sources)
    for pattern, unit in ((_PERCENT, "%"), (_GPA, " CGPA")):
        limits = list(dict.fromkeys(_values(pattern, text, limits=True)))
        for value in dict.fromkeys(_values(pattern, question)):
            for limit in limits[:MAX_NOTES]:
                if value != limit:
                    than = "less" if value < limit else "more"
                    notes.append(f"{value:g}{unit} is {than} than {limit:g}{unit}")
    if _MISS.search(question) and (rule := _AT_LEAST.search(text)):
        for count in sorted(question_counts(question)):
            need = math.ceil(float(rule[1]) * count / 100 - 1e-9)
            notes.append(
                f"{rule[1]}% of {count} = {need} classes to attend, "
                f"so {count} - {need} = {count - need} can be missed"
            )
    return notes[: 2 * MAX_NOTES]


def limits_of(question: str, source: Source) -> set[str]:
    """The numbers of this source that answer the student's number: its limits, and the
    classes that can be missed."""
    out: set[str] = set()
    for pattern in (_PERCENT, _GPA):
        if _values(pattern, question):
            out |= {f"{x:g}" for x in _values(pattern, source.content, limits=True)}
    if _MISS.search(question):
        out |= set(re.findall(r"= (\d+) can be missed", " ".join(number_notes(question, [source]))))
    return out


def short_messages(question: str, sources_text: str, notes: list[str]) -> list[ChatMessage]:
    start = (
        "Start with Yes or No, then give the rule that decides it"
        if is_yes_no(question)
        else "Start with the answer itself, never with Yes or No"
    )
    return load_prompt(PROMPT_VERSION).messages(
        start=start,
        notes=f"\n\nNotes:\n{format_notes(notes)}" if notes else "",
        sources=sources_text,
        question=question,
    )


# "According to [S1], the Director ..." and "[S1] states that the ..." -> "The ... [S1]"
_LEAD = re.compile(
    r"(^|(?<=[.!?])\s+)(?:(?:according to|as per|based on|from)\s+(?P<a>\[S\d+\]),?|"
    r"(?P<b>\[S\d+\])\s+(?:states?|says?|mentions?|specif(?:y|ies))(?:\s+that)?)"
    r"\s+(?P<said>[^.!?\n]*[^\n]?)",
    re.I,
)


# "No [S1] The policy says ..." -> "No, the policy says ... [S1]"
_VERDICT = re.compile(
    r"^\s*(yes|no)\b[\s,.:]*(?:(?:from|as per|according to)\s+)?((?:\[S\d+\]\s*)+)[\s,.:]*(?=\S)",
    re.I,
)


def _verdict_marker_last(text: str) -> str:
    """A marker right after Yes or No is meant for the reason that follows, which has none of
    its own then. Every sentence gets it and is checked against this source."""
    m = _VERDICT.match(text)
    rest = text[m.end() :].rstrip() if m else ""
    if not m:
        return text
    if "[S" in rest:  # the reason has its own marker; the same one twice says nothing more
        same = set(re.findall(r"S\d+", m[2])) <= set(re.findall(r"S\d+", rest))
        return f"{m[1].capitalize()}, {rest}" if same else text
    if re.match(r"The\b|A\b|An\b|If\b|Students?\b", rest):
        rest = rest[0].lower() + rest[1:]
    marked = [_with_marker(unit, m[2].strip()) for unit in split_sentences(rest)]
    return f"{m[1].capitalize()}, {' '.join(marked)}"


def _with_marker(unit: str, marker: str) -> str:
    end = unit[-1] if unit[-1:] in tuple(".!?") else ""
    return f"{unit[: len(unit) - len(end)].rstrip()} {marker}{end}"


def _marker_last(text: str) -> str:
    def moved(m: re.Match) -> str:
        said, marker = m["said"][:1].upper() + m["said"][1:], m["a"] or m["b"]
        if "[S" in said:
            return m[1] + said
        end = said[-1:] if said[-1:] in ".!?" else ""
        return f"{m[1]}{said[: len(said) - len(end)].rstrip()} {marker}{end}"

    return _LEAD.sub(moved, text)


# "No, the policy does not mention travel": nothing was found; it is no rule against it
NO_WORD_OF_IT = re.compile(
    r"\b(?:do|does|did|is|are)(?:\s+not|n't)\s+(?:\w+ly\s+)?(?:mention|specif|state[ds]?\b|"
    r"defin|provide\s+(?:any\s+)?(?:information|details)|say\s+(?:anything|whether|if))",
    re.I,
)


_GROUPED = re.compile(r"\[\s*S\d+\s*[,;]", re.I)


def cleaned(reply: str, question: str, sources: Mapping[int, Source]) -> str:
    """The reply with a source for each sentence that is quoted from one; "" for "not found"."""
    # "[S4,S5]" is two markers, "(S1)" and a bare "S1" are markers too
    reply = check_citations(reply, set(sources)).text if _GROUPED.search(reply) else reply
    text = re.sub(r"\(\s*(S\d+)\s*\)|(?<![\w\[.-])(S\d+)\b(?!\])", r"[\1\2]", reply.strip())
    if looks_not_found(text) or NOT_FOUND in text or NO_WORD_OF_IT.search(text):
        return ""
    text = _marker_last(_verdict_marker_last(text))
    text = cite_quotes(without_false_missing(text, question, sources), sources)
    text = with_proof(text, sources)
    text = cite_the_limit(text, {n: limits_of(question, s) for n, s in sources.items()})
    text = rule_instead(text, question)
    if unsound(text, question):
        log.info("short_answer_verdict_refused")
        return ""
    return text if check_citations(text, set(sources)).has_citations else ""


async def ask_short(
    question: str,
    ranked: Sequence[SearchHit],
    notes: list[str],
    *,
    chain: LLMChain,
    scope: DataScope,
) -> Short | None:
    """None: the AI could not be asked. text "": no answer with these few sources. The caller
    checks the text like any answer."""
    context = build_context(
        ranked[:SOURCES], budget=TOKENS, max_sources=SOURCES, max_per_document=SOURCES
    )
    if not context.sources:
        return None
    sources = context.by_number()
    messages = short_messages(
        question, context.text, [*notes, *number_notes(question, context.sources)]
    )
    try:
        reply = await chain.complete(messages, scope=scope, max_tokens=MAX_TOKENS, temperature=0)
    except AllProvidersFailed:
        return None  # the usual way tries again and says so
    text = cleaned(reply.text, question, sources)
    text = second_way(text, question, context.sources)  # D94
    text = right_line(text, question, context.sources)
    if text:  # D94: compared with more sources than the AI got
        wide = _wide(ranked, ALL_SOURCES)
        fixed = right_doer(text, question, wide.sources)
        if fixed == text:
            fixed = right_ending(text, question, wide.sources)
        if fixed != text:
            text, sources = fixed, wide.by_number()
    log.info("short_answer", found=bool(text), sources=len(sources))
    return Short(text, sources, reply, messages)


def _wide(ranked: Sequence[SearchHit], count: int = RULE_SOURCES) -> Context:
    return build_context(ranked, budget=RULE_TOKENS, max_sources=count, max_per_document=count)


def by_rule(question: str, ranked: Sequence[SearchHit]) -> tuple[str, dict[int, Source]]:
    """D94: the AI found nothing that holds: the rule itself, if one is about the question."""
    context = _wide(ranked)
    return rule_for(question, context.sources), context.by_number()
