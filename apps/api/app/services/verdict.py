"""Does the Yes or No of a small AI fit the rule it gives itself? (DECISIONS D93)

qwen2.5:3b leans to "No": with 80% attendance and a minimum of 75% it said "No, a minimum of
75% is needed", and "No, if the appeal is rejected the exam is cancelled" to a student whose
appeal was still open. The citation check can't see that, because every number and every word
stands in the source. A verdict that its own reason does not carry is not shown."""

import re
from collections.abc import Mapping

from app.services.context import Source
from app.services.grounding import split_sentences

PERCENT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*(?:%|percent\b|per\s*cent\b)", re.I)
_MARKER = re.compile(r"\[S(\d+)\]")
_VERDICT = re.compile(r"^\W*(yes|no)\b", re.I)
_MINIMUM = re.compile(r"\b(?:minimum|at\s+least|not\s+less\s+than|below)\b", re.I)
_MAXIMUM = re.compile(r"\b(?:maximum|at\s+most|not\s+more\s+than|up\s*to)\b", re.I)
_CONDITION = re.compile(r"\b(?:if|unless|when|once)\b([^,.;]*)", re.I)
_WORD = re.compile(r"[a-z]{4,}")
_COMMON = {"that", "this", "they", "their", "them", "then", "than", "with", "have", "been"}
_COMMON |= {"being", "will", "would", "your", "from", "there", "does", "student", "students"}
_NEAR = 40  # characters between "minimum" and its number
_STEM = 5  # "rejected" and "rejection", "attend" and "attendance"


def _percents(text: str) -> list[float]:
    return [float(m[1]) for m in PERCENT.finditer(text)]


def _limits(cue: re.Pattern, text: str) -> set[float]:
    return {
        float(m[1])
        for m in PERCENT.finditer(text)
        if cue.search(text[max(0, m.start() - _NEAR) : m.start()])
    }


def _stems(text: str) -> set[str]:
    return {w[:_STEM] for w in _WORD.findall(text.lower()) if w not in _COMMON}


def _compared(plain: str, question: str) -> tuple[float, float, bool] | None:
    """(the student's percentage, the one limit in the text, is it kept?). None: not clear."""
    given = set(_percents(question))
    low, high = _limits(_MINIMUM, plain), _limits(_MAXIMUM, plain)
    if len(given) != 1 or len(low) + len(high) != 1:
        return None
    (value,), (limit,) = given, low or high
    return value, limit, value >= limit if low else value <= limit


_DENIES = re.compile(r"\b(?:no|not|cannot|never|\w+n't)\b", re.I)


def rule_instead(text: str, question: str) -> str:
    """ "No, a student should have a minimum of 75% [S1]", asked with 80%: the rule is right and
    the No is wrong. The rule stays, with the comparison by code; what else decides the
    case is not known, so it is no "Yes"."""
    plain = _MARKER.sub(" ", text)
    verdict, compared = _VERDICT.match(plain), _compared(plain, question)
    if not verdict or not compared or (verdict[1].lower() == "yes") == compared[2]:
        return text
    value, limit, _ = compared
    reason = text[_VERDICT.match(text).end() :].lstrip(" ,.:")
    rules = [
        x
        for x in split_sentences(reason)
        if limit in _percents(x) and _MARKER.search(x) and not _DENIES.search(x)
    ]
    if not rules or value in _percents(rules[0]):
        return text
    marker = _MARKER.search(rules[0])[0]
    than = "exactly" if value == limit else "less than" if value < limit else "more than"
    rule = rules[0][:1].upper() + rules[0][1:]
    return f"{rule} {value:g}% is {than} {limit:g}% {marker}."


_YEARS = re.compile(r"\b(20\d{2})(?:\s*[-\u2010-\u2015/]\s*(?:20)?(\d{2})\b(?![-./]))?")


def _years(text: str) -> set[str]:
    return {y for m in _YEARS.finditer(text) for y in (m[1], f"20{m[2]}" if m[2] else m[1])}


def other_year(text: str, question: str, sources: Mapping[int, Source]) -> bool:
    """ "When is Convocation 2028?" answered with "8 December 2026": the question names a year
    that neither the answer nor the sources it cites know."""
    asked, said = _years(question), _years(text)
    if len(asked) != 1 or not said or asked & said:
        return False
    cited = [sources[int(n)] for n in _MARKER.findall(text) if int(n) in sources]
    return not any(asked & _years(f"{s.label}\n{s.content}") for s in cited)


_ALLOWED = re.compile(
    r"\b(?:is|are|be|was|were)\s+(?:\w+ly\s+)?(?:permitted|allowed|permissible)\b", re.I
)
_FORBIDDEN = re.compile(
    r"\b(?:not\s+(?:be\s+)?(?:permitted|allowed)|prohibited|forbidden|banned)\b", re.I
)
_LIMITED = re.compile(r"\b(?:not|no|only|unless|except\w*|without|until|prior|never)\b", re.I)
_ASKS_BAN = re.compile(r"\b(?:not|prohibited|forbidden|banned|illegal|violation|n't)\b", re.I)


def _against_itself(yes: bool, first: str, question: str) -> bool:
    """D97: "No, medicines prescribed by a doctor are permitted, but ...", "Yes, pets are
    prohibited". Only the words up to the first comma, and only without a limit in them."""
    clause = re.split(r"[,;:]", first.lstrip(" ,.:"), maxsplit=1)[0]
    if _ASKS_BAN.search(question):
        return False
    if yes:
        return bool(_FORBIDDEN.search(clause)) and not re.search(r"unless|except", clause, re.I)
    return bool(_ALLOWED.search(clause)) and not _LIMITED.search(clause)


def unsound(text: str, question: str) -> bool:
    """True: the text says Yes or No, and its own reason says otherwise or is about a case the
    student did not ask about."""
    plain = _MARKER.sub(" ", text)
    verdict = _VERDICT.match(plain)
    if not verdict:
        return False
    yes = verdict[1].lower() == "yes"
    if compared := _compared(plain, question):
        return yes != compared[2]
    asked = _stems(question)
    first = next((x for x in split_sentences(plain[verdict.end() :]) if _WORD.search(x)), "")
    if _against_itself(yes, first, question):
        return True
    # "No, if the appeal is rejected ...": the student did not say that it is rejected
    condition = _CONDITION.search(first)
    return bool(condition and _stems(condition[1]) - asked and not yes)


def cite_the_limit(text: str, results: Mapping[int, set[str]]) -> str:
    """The marker of a comparison goes to the source that prints the limit. results: for each
    source the numbers code found or worked out there (short_answer.limits_of). Only for
    sentences without any such number in the sources they cite."""
    out = []
    for line in text.splitlines():
        units = []
        for unit in split_sentences(line):
            cited = {int(n) for n in _MARKER.findall(unit)}
            said = set(re.findall(r"\d+(?:\.\d+)?", _MARKER.sub(" ", unit)))
            fits = [n for n, numbers in results.items() if numbers & said]
            if cited and fits and not cited & set(fits):
                first = _MARKER.search(unit)
                unit = (
                    unit[: first.start()] + f"[S{fits[0]}]" + _MARKER.sub("", unit[first.end() :])
                )
            units.append(unit)
        out.append(" ".join(units) if units else line)
    return "\n".join(out)
