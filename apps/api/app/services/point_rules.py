"""D97: rules with numbered points and what follows from them, looked up by code.

A policy lists offences as points of a level, and beside them "For Points 5, 6, and 7: a fine of
INR 15,000". A small AI joined the offence with the block of other points: a wrong amount with a
right source. Which number stands in which list is no matter of judgement, so code does it: the
point the question is about, its level, and the block that names its number (or the one for all
points of the level). The words are the document's own.

Nothing is said when no point has every word of the question, or when too many have."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.services.plan import Fact, Plan, words_of
from app.services.proof import amounts_in
from app.services.rows import Row
from app.services.search import SearchHit

MAX_POINTS = 3
SHOWN_WORDS = 24

_LABEL = re.compile(
    r"^\W*(level|category|stage|class|part|schedule)\s*[-\u2013\u2014]?\s*(\d{1,2}|[lI|]|[A-F]\b)",
    re.I,
)
_TOKEN = re.compile(
    r"(?P<block>\bfor\s+points?\s+(?P<list>\d[\d\s,&]*(?:(?:and|to|-|\u2013)[\d\s,&]*)*))"
    r"|(?P<every>^\W*(?:indicative\s+)?(?:consequences?|penalt(?:y|ies))\b)"
    r"|(?P<item>(?:^|(?<=\s))(?P<n>\d{1,2})\.\s?(?=[A-Z][a-z]))"
    r"|(?P<part>(?:^|(?<=[.)]\s))[A-H]\.\s+(?=[A-Z]))"
    r"|(?P<bullet>(?:^[eo\u00ab\u00bb\u00a9\u00ae@*\u2013-]|(?:^|(?<=\s))\u2022)\s+(?=[A-Z]))"
    r"|(?P<rest>^(?:any\s+)?one\s+or)",
    re.I | re.M,
)
_ENDING = re.compile(r"(?<=\w{4})(?:ing|ery|ed|er|e|y)$")
_FINE = re.compile(r"\b(?:fines?|fined|pay|paid|charged?|how\s+much|amount|cost)\b", re.I)
_DAYS = re.compile(r"\bsuspen\w+\b", re.I)
_ANY = re.compile(
    r"\b(?:penalt\w+|punish\w*|consequences?|what\s+(?:will\s+|can\s+)?happens?|"
    r"(?:what|which)\s+action)\b",
    re.I,
)
_WHICH = re.compile(r"\b(?:which|what)\s+(level|category|stage|class|part|schedule)\b", re.I)
_NAMED = re.compile(r"\b(level|category|stage|class|part|schedule)\s*-?\s*(\d{1,2}|[A-F])\b", re.I)
_MONEY = re.compile(r"\b(?:fines?|inr|rs|cost|recover\w*|fees?)\b|\u20b9|/-", re.I)
_NOT_ASKED = words_of(
    "how not fine fined pay paid charge amount cost much many days long suspend suspended "
    "suspension "
    "penalty penalties punishment punished punish consequence consequences happen happens action "
    "level category stage class part schedule misconduct offence offense rule student students "
    "university college campus someone somebody another other person caught found doing given "
    "must can will get bring bringing brought do does for into else "
    "falls under come comes considered classified type kind"
)


_A_FEE = words_of("fee tuition scholarship stipend")  # an amount, but no penalty


@dataclass
class _Block:
    points: frozenset[int] | None  # None: every point of the level
    head: Row
    lines: list[Row] = field(default_factory=list)


@dataclass
class _Level:
    label: str
    key: tuple[str, str] | None
    points: dict[int, Row] = field(default_factory=dict)
    blocks: list[_Block] = field(default_factory=list)


def _numbers(text: str) -> frozenset[int]:
    """ "5, 6, and 7" -> 5 6 7; "8 to 20" -> 8 ... 20."""
    out: set[int] = set()
    for a, b in re.findall(r"(\d+)(?:\s*(?:to|-|\u2013)\s*(\d+))?", text):
        out |= set(range(int(a), int(b) + 1)) if b and int(b) - int(a) < 100 else {int(a)}
    return frozenset(out)


def _key(match: re.Match) -> tuple[str, str]:
    number = "1" if match[2] in ("l", "I", "|") else match[2]
    return match[1].lower(), number.upper()


def _line(text: str) -> str:
    text = " ".join(text.split()).strip(" ;")
    return re.sub(r"(?<=\d)/$", "/-", text)  # the reader cuts the dash of "10,000/-"


def _cut(text: str, asked: frozenset[str] = frozenset()) -> str:
    """The first words of a long point; from the asked thing on when it stands further back."""
    words = _line(text).split()
    if len(words) <= SHOWN_WORDS:
        return " ".join(words)
    hits = [i for i, w in enumerate(words) if any(_alike(a, x) for a in asked for x in words_of(w))]
    start = max(0, hits[0] - SHOWN_WORDS // 2) if hits and hits[0] >= SHOWN_WORDS else 0
    end = start + SHOWN_WORDS
    shown = " ".join(words[start:end])
    return ("... " if start else "") + shown + (" ..." if end < len(words) else "")


def _levels(hits: Sequence[SearchHit]) -> list[_Level]:
    levels: dict[str, _Level] = {}
    for hit in sorted(hits, key=lambda h: h.chunk.chunk_index):
        section, content = hit.chunk.section or "", hit.chunk.content
        named = _LABEL.match(section)
        level = levels.setdefault(section, _Level(section, _key(named) if named else None))
        tokens, last = [], max(level.points, default=0)  # a list goes on in the next piece
        for token in _TOKEN.finditer(content):
            if token["item"]:
                # inside a line ("Misuse of 1. Willful breakage") only the next number is a point
                before = content[max(0, token.start() - 2) : token.start()]
                at_start = not before or before[-1] == "\n" or before[0] in ".)"
                if not at_start and int(token["n"]) not in (1, last + 1):
                    continue
                last = int(token["n"])
            tokens.append(token)
        for at, token in enumerate(tokens):
            end = tokens[at + 1].start() if at + 1 < len(tokens) else len(content)
            row = Row(hit, content[token.start() : end].strip(), {}, "")
            if token["item"]:
                number = int(token["n"])
                if len(row.text) > len(level.points[number].text if number in level.points else ""):
                    level.points[number] = row
            elif token["block"] or token["every"]:
                points = _numbers(token["list"]) if token["block"] else None
                if not any(b.points == points and b.lines for b in level.blocks):
                    level.blocks.append(_Block(points, row))
            elif token["bullet"] and level.blocks:
                block = level.blocks[-1]
                if _line(row.text) not in {_line(x.text) for x in block.lines}:
                    block.lines.append(row)
    return list(levels.values())


def _alike(a: str, b: str) -> bool:
    """ "damaging" and "damage", "possessing" and "possession", "forging" and "forgery"."""
    a, b = (_ENDING.sub("", x).rstrip("s") for x in (a, b))
    if min(len(a), len(b)) >= 5:
        return a[:5] == b[:5]
    return a == b  # "play" and "playing", but not "fire" and "firecrackers"


def _about(asked: frozenset[str], row: Row) -> bool:
    said = words_of(row.text)
    return all(any(_alike(a, s) for s in said) for a in asked)


def borrowed_fine(answer: str, question: str, pieces: Mapping[object, Sequence[SearchHit]]) -> bool:
    """D97: "The fine for losing a library book is INR 10,000": the amount stands in the block of
    other points, and no point is about a lost book. Only asked when `read_point_rules` found
    nothing. An amount that also stands outside such blocks is left alone."""
    if not re.search(r"\bfine[sd]?\b", question, re.I):
        return False
    amounts = {n for n, unit in amounts_in(answer) if unit == "money"}
    if not amounts:
        return False
    inside, outside = set(), set()
    for hits in pieces.values():
        lines = [r for x in _levels(hits) if x.points for b in x.blocks for r in b.lines]
        inside |= {n for r in lines for n, unit in amounts_in(_line(r.text)) if unit == "money"}
        for hit in hits:
            rest = hit.chunk.content
            for r in lines:
                if r.hit is hit:
                    rest = rest.replace(r.text, " ")
            outside |= {n for n, unit in amounts_in(rest) if unit == "money"}
    return bool(amounts & inside) and not amounts & outside


def _closest[T: tuple](asked: frozenset[str], points: Sequence[T]) -> list[T]:
    """The points with every word asked for. When there is none, the one that has more of them
    than any other, at least two and more than half: "a protest or demonstration" where the
    policy says "public demonstration". Its words are shown, so a student sees what it is about."""
    full = [x for x in points if _about(asked, x[2])]
    if full:
        return full
    counts = [sum(_about(frozenset({a}), x[2]) for a in asked) for x in points]
    top = max(counts, default=0)
    if top < 2 or 2 * top <= len(asked) or counts.count(top) > 1:
        return []
    return [points[counts.index(top)]]


def _wanted(question: str, lines: Sequence[Row]) -> list[Row]:
    """Only the fines for "what is the fine", only the suspension for "how many days"."""
    if _ANY.search(question):
        return list(lines)
    fine, days = _FINE.search(question), _DAYS.search(question)
    return [
        r
        for r in lines
        if (fine and _MONEY.search(r.text)) or (days and re.search(r"suspen", r.text, re.I))
    ]


def _bare(row: Row) -> str:
    """A line without its bullet, a point without its number."""
    return _TOKEN.sub("", row.text, count=1)


def _for(level: _Level, number: int | None) -> list[_Block]:
    own = [b for b in level.blocks if b.lines and b.points and number in b.points]
    return own or [b for b in level.blocks if b.lines and b.points is None]


def _title(level: _Level) -> str:
    """ "LEVEL - 3: Serious Misconduct and" -> "Level 3: Serious Misconduct"."""
    label = level.label
    if level.key and (named := _LABEL.match(label)):
        rest = label[named.end() :].strip(" :-\u2013\u2014")
        label = f"{level.key[0].capitalize()} {level.key[1]}" + (f": {rest}" if rest else "")
    return re.sub(r"\s+(?:and|or|of|the)$", "", _line(label))


def read_point_rules(question: str, pieces: Mapping[object, Sequence[SearchHit]]) -> Plan | None:
    """pieces: the text pieces of the documents that count, best document first."""
    which = _WHICH.search(question)
    follows = _ANY.search(question) or _FINE.search(question) or _DAYS.search(question)
    if not (which or follows):
        return None
    named = None if which else _NAMED.search(question)
    asked = words_of(_NAMED.sub(" ", question) if named else question) - _NOT_ASKED
    if (not asked and not named) or asked & _A_FEE:
        return None
    for hits in pieces.values():
        levels = _levels(hits)
        if named:
            levels = [x for x in levels if x.key == _key(named)]
        if which:
            levels = [x for x in levels if x.key and x.key[0] == which[1].lower()]
        facts = _facts(question, asked, levels, bool(which))
        if facts:
            return Plan("points", facts)
    return None


def _facts(
    question: str, asked: frozenset[str], levels: Sequence[_Level], which: bool
) -> list[Fact]:
    if not asked:  # "the fine for Level 2": every block of the level
        out = []
        for level in levels:
            for block in level.blocks:
                if lines := _wanted(question, block.lines):
                    whom = ", " + _line(block.head.text).rstrip(":") if block.points else ""
                    text = f"{_title(level)}{whom}: " + "; ".join(_line(_bare(x)) for x in lines)
                    out.append(Fact("", text, (block.head, *lines), True))
        return out
    found = _closest(asked, [(x, n, p) for x in levels for n, p in x.points.items()])
    if not found or len(found) > MAX_POINTS:
        return []
    facts = []
    for level, number, point in found:
        said = f'{_title(level)}, point {number} ("{_cut(_bare(point), asked)}")'
        if which:
            facts.append(Fact("", said, (point,), True))
            continue
        blocks = _for(level, number)
        lines = [r for b in blocks for r in _wanted(question, b.lines)]
        none = ""
        if not lines and re.search(r"\bfine[sd]?\b", question, re.I):
            # expulsion and no fine: a small AI gave the fine of another point instead
            lines = [x for b in blocks for x in b.lines]
            none = "no fine is named here. What follows is "
        if not lines:
            return []  # half an answer would look like the whole one
        text = f"{said}: {none}" + "; ".join(_line(_bare(x)) for x in lines)
        heads = [b.head for b in blocks]
        facts.append(Fact("", text, (point, *heads, *lines), True))
    return facts
