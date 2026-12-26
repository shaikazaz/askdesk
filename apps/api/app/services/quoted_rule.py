"""What code can still say when the small AI finds nothing or changes a quote (DECISIONS D94).

`rule_for`: the sentence of the documents that is about the question, word for word. For
"My attendance is 65%. Can I appeal?" that is "no appeal is considered for students below 60%
attendance", with "65% is more than 60%" worked out by code. No Yes or No: the student reads the
rule itself. `right_ending`: "released in the name of SRM University" when the source goes on
with "... in the name of Faculty supervisor"."""

import math
import re
from collections.abc import Sequence

from app.services.context import Source
from app.services.datecheck import find_dates
from app.services.plan import words_of
from app.services.rows import cells_of
from app.services.verdict import PERCENT

MIN_WORDS, MAX_WORDS = 6, 60
ENOUGH = 0.6  # of the question's words must stand in the sentence
_NEEDS = 3  # and at least so many
_LIMIT = re.compile(
    r"\b(?:minimum|maximum|at\s+least|at\s+most|below|above|not\s+exceed|exceed\w*|up\s*to|"
    r"not\s+more\s+than|less\s+than)\b",
    re.I,
)
_LEAVE = re.compile(r"\b(?:leaves?|miss|bunk|skip|absent|chh?utt?i(?:yan)?)\b", re.I)
_HOW_MANY = re.compile(r"\b(?:how\s+(?:many|much)|kitn[aei])\b", re.I)
_MINIMUM = re.compile(
    r"\b(?:minimum|at\s+least)(?:\s+of)?\s+(\d{1,3}(?:\.\d+)?)\s*%\s*(?:of\s+)?attendance", re.I
)
_WHO = re.compile(r"\b(?:who|whom|whose|kaun|kisk[aei]|kisne)\b", re.I)
_BEFORE_WHO = re.compile(
    r"\b(?:and|but|or|by|to|from|with|for|of|on|in|me|know|then|also|so|tell|say|is)\s*$", re.I
)
_WORD = re.compile(r"[a-z0-9]+")
MIN_RUN = 4
NAME_WORDS = 8
_VERB = re.compile(
    r"\b(?:is|are|was|were|will|shall|should|must|can|cannot|may|has|have|had|appl\w+)\b", re.I
)
_STARTS = re.compile(r"(?:The|No|Any|All|If|Students?|Each|Every)\s+[a-z]")
_FILE = re.compile(r"/\s*\d+\s*/\s*20\d\d")  # "SRM/Off/Policies/31/2023": a letterhead
_ASKS_NUMBER = re.compile(
    r"\b(?:how\s+(?:many|much|often|long|soon|early)|when|kitn[aei]|kab)\b", re.I
)
_NUMBER = re.compile(r"\d|\b(?:one|two|three|four|five|six|once|twice|week|month|day)\b", re.I)
_TOTAL = re.compile(r"\b(?:cumulative|overall|together|altogether|combined|in\s+all)\b", re.I)


def asks_who(question: str) -> bool:
    """D99: "Who signs it?", not "What happens to students who have not paid?"."""
    for m in _WHO.finditer(question):
        before = question[: m.start()].rstrip()
        if m[0][0] in "kK" or not before or not before[-1].isalnum() or _BEFORE_WHO.search(before):
            return True
    return False


def _words(text: str) -> frozenset[str]:
    return words_of(_TOTAL.sub("total", text))


_SHORT_FOR = re.compile(r"\b(Ph|Dr|Prof|Mr|Mrs|Ms|Assoc|Asst|St|B|M)\.(?=\s+[A-Z])")


def sentences_of(text: str) -> list[str]:
    """The sentences of a source: wrapped lines are joined, table rows are left out."""
    lines = [x.strip() for x in text.splitlines() if x.strip() and not cells_of(x)]
    # a line that starts like a sentence ends a heading or a list above it
    joined = "".join(f"\n{x}" if _STARTS.match(x) else f" {x}" for x in lines)
    joined = _SHORT_FOR.sub(lambda m: f"{m[1]}\u2024", joined)  # "Ph. D", "Dr. Rao" end no sentence
    parts = re.split(
        r"(?<=[.?!])\s+(?=[A-Z0-9])|\s*[\u2022\uf0b7\n]\s*|\s+(?=\d{1,2}\.\d{1,2}\)\s)", joined
    )
    parts = [
        re.sub(r"^\W*(?:\(?(?:\d{1,2}\.\d{1,2}|[a-z0-9]{1,2})[.)]\s+)?", "", p).strip()
        for p in parts
    ]
    parts = [p.replace("\u2024", ".") for p in parts]
    # "9.1 Students availing ...": the number of the paragraph, not a figure of the rule
    parts = [re.sub(r"^\d{1,2}(?:\.\d{1,2})+[.)]?\s+(?=[A-Z])", "", p) for p in parts]
    # a raised "th" of the next line that slid behind the sentence: "... and Kanuma). th 3."
    parts = [re.sub(r"(?<=[.)])\s+(?:st|nd|rd|th)(?:\s+\d{1,2}\.?)?$", "", p) for p in parts]
    parts = [re.sub(r"^(?:Therefore|Hence|Thus|Accordingly|However),?\s+", "", p) for p in parts]
    return [
        p
        for p in parts
        # "The schedule is as follows:" announces something and says nothing itself (D99)
        if MIN_WORDS <= len(p.split()) <= MAX_WORDS and not _FILE.search(p) and p[-1] != ":"
    ]


# --- D99: which piece has the sentence that is about the question? ------------------------------

_SAME_START = 5  # "approval" and "approves", "publication" and "published"


def _has(word: str, words: frozenset[str]) -> bool:
    return (
        word in words
        or word in _ALWAYS_THERE
        or (len(word) >= _SAME_START and any(w[:_SAME_START] == word[:_SAME_START] for w in words))
    )


_ALWAYS_THERE = words_of("follow followed holds applies")


def coverage(question: str, text: str, title: str = "") -> float:
    """The share of the question's words that one sentence of the text has, with its title."""
    return max((share for share, _ in _covering(question, text, title)), default=0.0)


# how the question asks, not what about: no sentence of a document has these words
_ASKING = words_of(
    "how long many much often stay still because why who whom whose where there happen happens "
    "actually really exactly currently now ago last ended week weeks"
)


def _covering(question: str, text: str, title: str) -> list[tuple[float, str]]:
    asked = _words(question) - _ASKING
    named = _words(title)
    out = []
    days = {f.day for f in find_dates(question)}
    for sentence in sentences_of(text) if len(asked) >= _NEEDS else ():
        if days and not days <= {f.day for f in find_dates(sentence)}:
            continue  # "which exams start on 5 January?": a sentence about the 4th is no answer
        own = _words(sentence)
        if sum(_has(w, own) for w in asked) >= 2:
            share = sum(_has(w, own | named) for w in asked) / len(asked)
            out.append((share, sentence))
    return out


_SEVERAL = re.compile(r"\b(?:dates|days|times|timings|sessions|amounts|limits)\b", re.I)


def all_of_them(text: str, question: str, sources: Sequence[Source]) -> str:
    """D99: "On which dates are there no exams?" answered with "15 January", while the sentence
    says "14, 15 and 16 January": the sentence itself is the answer."""
    if len(text.split()) > MAX_WORDS:
        return text
    if _WHICH_ONE.search(question):
        # "Which timetable is followed?" - "Circular 10 is followed": nothing the answer adds
        # stands in the sentence that is about the question
        new = {w for w in _words(re.sub(r"\[S\d+\]", " ", text)) if w.isalpha()}
        new = {w for w in new if not _has(w, _words(question))} - _SAID_ANYWAY
        full = said_there(question, sources) if new else ""
        if full and not any(_has(w, _words(full)) for w in new):
            return full
    if not _SEVERAL.search(question):
        return text
    given = _figures(question)
    said = _figures(re.sub(r"\[S\d+\]", " ", text)) - given
    full = said_there(question, sources)
    theirs = _figures(re.sub(r"\[S\d+\]", " ", full)) - given
    return full if said and said < theirs else text


_WHICH_ONE = re.compile(r"^\W*(?:which|what)\s+(?!is\b|are\b|was\b|happens?\b)[a-z]", re.I)


def _figures(text: str) -> set[str]:
    for f in reversed(find_dates(text)):  # "15-01-2027" is the 15th, not also a 1
        text = f"{text[: f.start]} {f.day.day} {f.day.year} {text[f.end :]}"
    return {x.lstrip("0") for x in re.findall(r"\d+", text)}


SAYS_IT = 0.8
WHOLE_PIECE, PIECE_WORDS = 0.99, 220


def covered_by(question: str, text: str, title: str) -> bool:
    """One sentence has nearly every word of the question, or a short piece has all of them:
    "the university is closed. ... Conferences will continue."."""
    if coverage(question, text) >= SAYS_IT:
        return True
    said = " ".join(sentences_of(text))
    asked = _words(question) - _ASKING
    if len(asked) < _NEEDS or len(said.split()) > PIECE_WORDS:
        return False
    known = _words(f"{said} {title}")
    return sum(_has(w, known) for w in asked) >= WHOLE_PIECE * len(asked)


def said_there(question: str, sources: Sequence[Source]) -> str:
    """D99: the AI says that it found nothing, and one sentence has nearly every word of the
    question: "No examinations will be held on ... (Bhogi, Sankranthi and Kanuma)". That
    sentence is shown as it is. "": no such sentence, and "not found" stands."""
    rated = [
        (share, -s.n, sentence, s)
        for s in sources
        for share, sentence in _covering(question, s.content, "")
        if _VERB.search(sentence)
        and (_NUMBER.search(sentence) or not _ASKS_NUMBER.search(question))
    ]
    best = max(rated, key=lambda x: x[:2], default=None)
    return _cited(best[2], best[3]) if best and best[0] >= SAYS_IT else ""


def best_sentence_first[T](question: str, ranked: Sequence[T], top: int) -> list[T]:
    """The small AI reads only the first pieces. When a later piece has a sentence with more of
    the question's words than any of them, it is read first: "Whose approval completes the
    registration?" stood in the ninth piece, and the AI named an office of the first one."""
    if len(ranked) <= top:
        return list(ranked)
    rated = [
        (coverage(question, h.chunk.content, h.document.title or ""), -i, h)
        for i, h in enumerate(ranked)
    ]
    best = max(rated, key=lambda x: x[:2])
    if best[0] < ENOUGH or best[0] <= max(x[0] for x in rated[:top]):
        return list(ranked)
    return [best[2], *(h for h in ranked if h is not best[2])]


_NEW_WORDS_MISSING = 0.5


def made_up(text: str, question: str, sources: Sequence[Source]) -> bool:
    """D99: "The two outcomes are a report and a presentation [S1]", and S1 has no report. The
    words an answer adds to the question must stand in the sources it was given. Numbers have
    their own check; Yes and No have theirs (services/verdict.py)."""
    # all the sources the AI was given: a right answer with the number of the wrong source is
    # not made up, the grounding check moves its marker
    cited = any(f"[S{s.n}]" in text for s in sources)
    said = _words(re.sub(r"\[S\d+\]", " ", text))
    new = {w for w in said if w.isalpha() and not _has(w, _words(question))} - _SAID_ANYWAY
    if not cited or not new:
        return False
    known = _words(" ".join(f"{s.content} {s.title} {s.section or ''}" for s in sources))
    lost = [w for w in new if not _has(w, known)]
    return len(lost) >= _NEW_WORDS_MISSING * len(new)


_SAID_ANYWAY = words_of(
    "yes no not only also must should able need needed required allowed permitted according "
    "states stated says mentioned because however therefore section policy document rule"
)


def _cited(sentence: str, source: Source) -> str:
    end = sentence[-1:] if sentence[-1:] in tuple(".!?") else ""
    said = sentence[: len(sentence) - len(end)].rstrip()
    return f"{said[:1].upper()}{said[1:]} [S{source.n}]."


def _limits(sentence: str) -> list[float]:
    return [
        float(m[1])
        for m in PERCENT.finditer(sentence)
        if _LIMIT.search(sentence[max(0, m.start() - 45) : m.start()])
    ]


def _leaves(question: str, sources: Sequence[Source]) -> str:
    """ "How many leaves can I take?": the documents set an attendance, not a number of leaves."""
    if not (_LEAVE.search(question) and _HOW_MANY.search(question)):
        return ""
    for source in sources:
        for sentence in sentences_of(source.content):
            if m := _MINIMUM.search(sentence):
                rest = 100 - float(m[1])
                if 0 < rest < 100:
                    return (
                        f"{_cited(sentence, source)} 100% - {m[1]}% = {rest:g}%, so at most "
                        f"{rest:g}% of the classes of a course can be missed [S{source.n}]."
                    )
    return ""


# "What is the salary of the Director?": the rule must speak of a salary
_THE_THING = re.compile(
    r"\bwhat(?:'s|\s+is|\s+are|\s+was)?\s+(?:the\s+)?(?:\w+\s+)?(\w{4,})\s+(?:of|for)\b", re.I
)
_ANY_THING = _words(
    "rule rules policy procedure process condition conditions limit time period penalty meaning "
    "purpose role duty duties consequence consequences requirement requirements punishment"
)


def rule_for(question: str, sources: Sequence[Source]) -> str:
    """The rule in the documents' own words, or "": nothing is close enough."""
    if said := _leaves(question, sources):
        return said
    asked = _words(question) - _ASKING
    given = list(dict.fromkeys(float(m[1]) for m in PERCENT.finditer(question)))
    if len(asked) < (2 if given else _NEEDS):
        return ""
    thing = _THE_THING.search(question)
    needed = _words(thing[1]) - _ANY_THING if thing and not given else frozenset()
    best: tuple[float, str, Source] | None = None
    for source in sources:
        for sentence in sentences_of(source.content):
            if not needed <= _words(sentence):
                continue
            if _ASKS_NUMBER.search(question) and not _NUMBER.search(sentence):
                continue
            if not _VERB.search(sentence):
                continue  # a heading or a table read as text
            theirs = _words(sentence)
            shared = asked & theirs
            limits = _limits(sentence) if given else []
            score = len(shared) / len(asked) + (0.3 if limits else 0)
            score += 0.5 if given and "total" in shared else 0  # a limit for the sum
            # the student's number needs a limit; fewer words are enough then
            enough = 2 if limits else max(_NEEDS, math.ceil(ENOUGH * len(asked) - 1e-9))
            if len(shared) >= enough and (best is None or score > best[0] + 1e-9):
                best = score, sentence, source
    if best is None:
        return ""
    _, sentence, source = best
    text = _cited(sentence, source)
    limits = list(dict.fromkeys(_limits(sentence)))
    if given and len(limits) == 1:
        value, limit = max(given), limits[0]
        than = "exactly" if value == limit else "less than" if value < limit else "more than"
        text += f" {value:g}% is {than} {limit:g}% [S{source.n}]."
    return text + _length_beside(question, sentence, source)


_LENGTH = re.compile(r"\b(\d+)\)?[\s-]*(day|week|month|year|hour)s?\b", re.I)


def _length_beside(question: str, sentence: str, source: Source) -> str:
    """ "My trip ended 40 days ago": beside "within 34 days of the trip" the two are compared."""
    asked, limit = _LENGTH.findall(question), _LENGTH.findall(sentence)
    if len(asked) != 1 or len(limit) != 1 or asked[0][1].lower() != limit[0][1].lower():
        return ""
    (value, unit), (most, _) = asked[0], limit[0]
    if int(value) == int(most):
        return ""
    than = "more" if int(value) > int(most) else "less"
    return f" {value} {unit.lower()}s is {than} than {most} {unit.lower()}s [S{source.n}]."


_DENIED_THING = re.compile(
    r"\b(?:not|n't)\s+(?:\w+ly\s+)?(?:mention|specify|state|provide|include|contain|say)\s+"
    r"(?:(?:any|anything|information|details|about|on|a|an|the|of|regarding)\s+)*"
    r"(?P<what>[\w\s'-]+?)(?=\s+(?:for|in|on|of|at|by|from|to|about)\b|[.,;\[]|$)",
    re.I,
)


def denied_but_said(text: str, question: str, sources: Sequence[Source]) -> str:
    """D99: "The circular does not mention any compensatory day [S1]", and S1 says "If required, a
    compensatory working day will be scheduled". The claim of the AI is wrong, and the sentence
    it overlooked is the answer. The thing must be one the question asks about."""
    m = _DENIED_THING.search(text)
    what = _words(m["what"]) & _words(question) if m else frozenset()
    if not what or not any(len(w) >= 6 for w in what):
        return ""
    for source in sources:
        if f"[S{source.n}]" not in text:
            continue
        for sentence in sentences_of(source.content):
            if what <= _words(sentence) and _VERB.search(sentence):
                return _cited(sentence, source)
    return ""


_GPA = re.compile(r"\b[cs]?gpa\s*(?:of|is|=|:)?\s*(\d{1,2}(?:\.\d+)?)", re.I)
_NO = re.compile(r"^\W*no\b", re.I)


def second_way(text: str, question: str, sources: Sequence[Source]) -> str:
    """ "No, a CGPA of 8.00 is needed" to a student with 7.5, while the same rule goes on "or
    7.00 with a published paper": a No that hides the way that is open. The whole rule is shown
    instead, without a verdict."""
    given = {float(m[1]) for m in _GPA.finditer(question)}
    if len(given) != 1 or not _NO.match(text):
        return text
    (value,) = given
    for source in sources:
        if f"[S{source.n}]" not in text:
            continue
        rules = [x for x in sentences_of(source.content) if _GPA.search(x)]
        limits = [float(m[1]) for x in rules for m in _GPA.finditer(x)]
        if any(x > value for x in limits) and any(x <= value for x in limits):
            return " ".join(_cited(x, source) for x in rules[:3])
    return text


def _run(said: list[str], source: list[str]) -> tuple[int, int, int]:
    """(length, end in said, end in source) of the longest run of the same words."""
    best = (0, 0, 0)
    for i in range(len(said)):
        for j in range(len(source)):
            k = 0
            while i + k < len(said) and j + k < len(source) and said[i + k] == source[j + k]:
                k += 1
            if k > best[0]:
                best = (k, i + k, j + k)
    return best


def right_ending(text: str, question: str, sources: Sequence[Source]) -> str:
    """For "who" and "whose": an answer that follows a source word for word and then names
    somebody else than the source does becomes the sentence of the source."""
    if not asks_who(question) or len(text.split()) > MAX_WORDS:
        return text
    said = _WORD.findall(re.sub(r"\[S\d+\]", " ", text).lower())
    asked = _words(question)
    cited = {s.document_id for s in sources if f"[S{s.n}]" in text}
    for source in sources:  # all that were found: the AI may not have seen the right one
        for sentence in sentences_of(source.content):
            words = _WORD.findall(sentence.lower())
            length, end, at = _run(said, words)
            name, theirs = said[end:], words[at:]
            if not (length >= MIN_RUN and name and theirs) or set(name) & set(theirs[:NAME_WORDS]):
                continue
            # D97: "be submitted to the" stands in every policy. In a document the answer does
            # not cite, the sentence must have at least half of the words of the question
            about = asked and 2 * len(asked & _words(sentence)) >= len(asked)
            if about or source.document_id in cited:
                return _cited(sentence, source)
    return text


_PAIR = re.compile(r"^\W*([^:\n]{3,60}):[ \t]+(\S[^\n]{2,80})$", re.M)
MIN_PAIRS = 3  # so many "label: value" lines are a list


_NON = re.compile(r"\bnon\b", re.I)


def right_line(text: str, question: str, sources: Sequence[Source]) -> str:
    """D97: "Technical clubs: Head of Department / Sports: Director - Sports": asked who is
    responsible for technical clubs, the AI gave the name of the next line. When the answer names
    a line that has nothing of the question, and one line fits it, that line is the answer."""
    if not asks_who(question) or len(text.split()) > MAX_WORDS:
        return text
    asked, said = _words(question), _words(text)
    for source in sources:
        pairs = _PAIR.findall(source.content) if f"[S{source.n}]" in text else []
        if len(pairs) < MIN_PAIRS:
            continue
        # most words of the question first, then the fewest others ("Non-Technical clubs")
        ranked = sorted(((-len(asked & _words(a)), len(_words(a) - asked), a, b) for a, b in pairs))
        names = [(len(_words(b)), a) for a, b in pairs if _words(b) and _words(b) <= said]
        # "Director - Sports", not also "Respective Director"
        named = [a for size, a in names if size == max(names)[0]]
        (shared, more, label, value), second = ranked[0], ranked[1]
        clear = shared <= -2 and (shared, more) < second[:2]
        # D99: "Non-Technical clubs" is the opposite of the "technical clubs" asked about
        opposite = [a for a in named if _NON.search(a) and not _NON.search(question + label)]
        if clear and named and (opposite or not any(asked & _words(a) for a in named)):
            return f"{label.strip()}: {value.strip()} [S{source.n}]"
    return text


_WHO_DOES = re.compile(
    r"^\W*(?:who|which\s+(?:office|authority|committee|department|person))\s+"
    r"(?:(?:will|shall|can|must|should|may)\s+)?([a-z]{4,})\b",
    re.I,
)
_NOT_A_DEED = {"will", "shall", "must", "should", "have", "does", "were", "said", "called"}
_DOER = r"\w*\s+(?:only\s+)?by\s+(?:the\s+|an?\s+)?((?:[\w&'\u2019-]+\s*){1,10})"


def right_doer(text: str, question: str, sources: Sequence[Source]) -> str:
    """D97: "Who issues the formal orders?" was answered with the office that reports the case,
    while the policy says "formal orders shall be issued by the Office of the Registrar". A
    sentence that names the doer of the asked deed is shown when the answer names another."""
    deed = _WHO_DOES.match(question)
    if not deed or deed[1].lower() in _NOT_A_DEED or len(text.split()) > MAX_WORDS:
        return text
    verb = re.sub(r"(?:es|s|e)$", "", deed[1].lower())
    rest = question[deed.end() :]
    asked = {w for w in _words(rest) if not w.isdigit()}
    said = _words(text) - asked
    best: tuple[int, str, Source] | None = None
    pattern = re.compile(rf"\b{re.escape(verb)}{_DOER}", re.I)
    for source in sources:
        for sentence in sentences_of(source.content):
            shared = len(asked & _words(sentence))
            if shared < max(2, len(asked) / 2) or not (doer := pattern.search(sentence)):
                continue
            if _words(doer[1]) & said:
                return text  # the answer names the doer
            if best is None or shared > best[0]:
                best = shared, sentence, source
    return _cited(best[1], best[2]) if best else text
