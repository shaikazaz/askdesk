"""Cheap grounding check on a finished answer (SPEC E2, E3; owner's rule D, 2026-12-16).

1. Markers written after the full stop ("75%. [S1]") are moved before it ("75% [S1].") so
   each marker belongs to its sentence.
2. The answer is split into units: sentences, or a whole list (with its "... used for:"
   line), so one citation at the end of a list covers the list. After a line ending in ":",
   plain lines without a list mark also belong to the list, up to the first one with [S#].
3. A unit without a valid [S#] is dropped (E2: cite after every sentence), except: the
   citation of a paragraph's last sentence covers the earlier sentences of that paragraph
   (owner, 2026-12-16, Q8: the dropped first sentence was the actual answer). Their numbers
   are checked against that source, and the cover only counts if the last sentence is kept,
   so a kept sentence is never left without a marker after it.
4. Every number in a unit (days, years, amounts, percentages) must appear in the text or
   label of a source that unit cites; otherwise the unit is dropped. The label counts, so
   "changed by Circular 10 dated 18 Nov 2026" is grounded by "[S2] ... Circular 10 ·
   2026-11-18".
5. Wording check (owner's Q2, 2026-12-16): a unit with one citation whose words are clearly
   from another source gets that source's marker. Q2: the model wrote "one week post the
   event [S1]"; [S1] (page 2) says "at least a week in advance ... Post the event", [S2]
   (page 4) says "latest by one week post the event". Measure: the longest run of words the
   unit shares with a source. It moves only if another single source shares at least
   MIN_SHARED_RUN words in a row, covering MIN_QUOTED_SHARE of the unit's words (the unit is
   really quoted from it), and MOVE_MARGIN more than the cited one (ties: no move). The
   number check then runs against the new source. (Groq's Q2 paraphrase shared only the
   generic "within one week after" with the Attendance Policy: 4 of 12 words, no move.)
If no unit is left, the caller turns the answer into "not found".
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.services.context import Source

_MARKER = re.compile(r"\[S(\d+)\]")
_MARKERS_AFTER_STOP = re.compile(r"([.!?])((?:\s*\[S\d+\])+)")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'*" + "\u201c\u2018" + "])")
# "B.", "B.Sc.", "Dr." at the end of a piece: an abbreviation, not the end of a sentence.
_ABBREVIATION_END = re.compile(
    r"(?:\b[A-Z](?:\.[A-Za-z]{1,3})*|\b(?:Dr|Mr|Mrs|Ms|Prof|No|St|Sr|Jr|vs|approx))\.$"
)
# "- x", "1. x", "2) x", "a. x", "b) x" (lowercase only: "B. Tech ..." is not a list item)
_LIST_ITEM = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)]|[a-z][.)])\s+")
_NUMBER = re.compile(r"\d+")
_WORD = re.compile(r"[^\W_]+")
MIN_SHARED_RUN = 4  # words in a row the better source must share with the sentence
MIN_QUOTED_SHARE = 0.6  # ... covering this share of the sentence's words
MOVE_MARGIN = 2  # ... and this many more than the cited source
_THOUSANDS = re.compile(r"(?<=\d),(?=\d)")


@dataclass(frozen=True)
class Grounded:
    text: str
    kept: int
    dropped_uncited: int = 0
    dropped_ungrounded: int = 0
    unsupported_numbers: list[int] = field(default_factory=list)
    moved_citations: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.dropped_uncited or self.dropped_ungrounded or self.moved_citations)


def move_markers_before_stop(text: str) -> str:
    return _MARKERS_AFTER_STOP.sub(lambda m: f" {m.group(2).strip()}{m.group(1)}", text)


def split_sentences(line: str) -> list[str]:
    pieces: list[str] = []
    for piece in _SENTENCE_BREAK.split(line.strip()):
        if pieces and _ABBREVIATION_END.search(pieces[-1]):
            pieces[-1] += " " + piece
        else:
            pieces.append(piece)
    return [p for p in pieces if p.strip()]


def _paragraphs(text: str) -> list[tuple[str, list[str], int]]:
    """[("list", [unit], paragraph) | ("text", [sentence, ...], paragraph)], one per line or
    list. As in Markdown, a paragraph ends at a blank line (a single line break, like the
    "  \n" hard break gpt-oss writes, stays inside it); a list is a paragraph of its own."""
    out: list[tuple[str, list[str], int]] = []
    lines = text.splitlines()
    paragraph = 0
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            paragraph += 1
            i += 1
            continue
        has_next = i + 1 < len(lines) and lines[i + 1].strip()
        intro = line.endswith(":") and has_next
        if intro or _LIST_ITEM.match(line):
            block = [line]
            i += 1
            while i < len(lines) and lines[i].strip():
                # bullets always continue the list; plain lines only after an intro and
                # until the list's citation (Q7: "a. Field data collection\nLaboratory ...")
                plain_ok = intro and not _MARKER.search("\n".join(block))
                if not (_LIST_ITEM.match(lines[i]) or plain_ok):
                    break
                block.append(lines[i].rstrip())
                i += 1
            paragraph += 1
            out.append(("list", ["\n".join(block)], paragraph))
            paragraph += 1
            continue
        out.append(("text", split_sentences(line), paragraph))
        i += 1
    return out


def numbers_in(text: str) -> set[int]:
    return {int(n) for n in _NUMBER.findall(_THOUSANDS.sub("", text))}


def _claimed_numbers(unit: str) -> set[int]:
    """Numbers the answer states: not [S#] markers and not list marks like "2)"."""
    lines = (_LIST_ITEM.sub("", line, count=1) for line in _MARKER.sub("", unit).splitlines())
    return numbers_in("\n".join(lines))


def _supported(n: int, allowed: set[int]) -> bool:
    """A full year must appear as written: "AY 2025-26" does not ground "2026" (owner's Q4
    mistake came from exactly that calendar)."""
    if n == 0 or n in allowed:  # "11:00" -> 0 says nothing
        return True
    if n < 100:  # "2027-28" when the source writes "2027-2028"
        return any(a >= 1900 and a % 100 == n for a in allowed)
    return False


def _missing_numbers(
    unit: str, cited: list[int], sources: Mapping[int, Source], trusted: set[int] = frozenset()
) -> list[int]:
    allowed: set[int] = set(trusted)
    for n in cited:
        allowed |= numbers_in(sources[n].label) | numbers_in(sources[n].content)
    return sorted(n for n in _claimed_numbers(unit) if not _supported(n, allowed))


def _cited(unit: str, sources: Mapping[int, Source]) -> list[int]:
    return [int(n) for n in _MARKER.findall(unit) if int(n) in sources]


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(_MARKER.sub(" ", text))]


def shared_run(a: list[str], b: list[str]) -> int:
    """Length of the longest run of words that a and b have in common."""
    best = 0
    previous = [0] * (len(b) + 1)
    for word in a:
        current = [0] * (len(b) + 1)
        for j, other in enumerate(b, start=1):
            if word == other:
                current[j] = previous[j - 1] + 1
                best = max(best, current[j])
        previous = current
    return best


def better_source(unit: str, cited: int, sources: Mapping[int, Source]) -> int | None:
    """The one source the unit's wording clearly comes from, if it is not the cited one."""
    words = _words(unit)
    runs = {n: shared_run(words, _words(s.content)) for n, s in sources.items()}
    top = max(runs.values(), default=0)
    leaders = [n for n, r in runs.items() if r == top]
    if len(leaders) != 1 or leaders[0] == cited:
        return None
    if top < MIN_SHARED_RUN or top < MIN_QUOTED_SHARE * len(words):
        return None
    if top < runs.get(cited, 0) + MOVE_MARGIN:
        return None
    return leaders[0]


def repoint(unit: str, sources: Mapping[int, Source]) -> tuple[str, bool]:
    cited = set(_cited(unit, sources))
    if len(cited) != 1:
        return unit, False  # several sources (or none): leave it to the model
    (n,) = cited
    better = better_source(unit, n, sources)
    if better is None:
        return unit, False
    return unit.replace(f"[S{n}]", f"[S{better}]"), True


def ground_answer(
    text: str, sources: Mapping[int, Source], *, trusted_numbers: set[int] = frozenset()
) -> Grounded:
    """trusted_numbers: numbers AskDesk itself gave the model (today's date and the dates it
    resolved from "tomorrow" or "next week", SPEC D10). They need no source."""
    text = move_markers_before_stop(text)
    kept_paragraphs: list[tuple[str, list[str]]] = []
    kept = uncited = ungrounded = moved = 0
    unsupported: list[int] = []
    lines = []
    for kind, units, paragraph in _paragraphs(text):
        repointed = [repoint(unit, sources) for unit in units]
        moved += sum(1 for _, changed in repointed if changed)
        lines.append((kind, [unit for unit, _ in repointed], paragraph))
    # each paragraph's closing citation, if its last sentence survives the check
    covers: dict[int, list[int]] = {}
    for _, units, paragraph in lines:
        cover = _cited(units[-1], sources)  # later lines of the paragraph overwrite this
        missing_last = _missing_numbers(units[-1], cover, sources, trusted_numbers)
        covers[paragraph] = [] if missing_last else cover
    for kind, units, paragraph in lines:
        cover = covers[paragraph]
        kept_units = []
        for unit in units:
            cited = _cited(unit, sources) or cover
            if not cited:
                uncited += 1
                continue
            missing = _missing_numbers(unit, cited, sources, trusted_numbers)
            if missing:
                ungrounded += 1
                unsupported.extend(missing)
                continue
            kept_units.append(unit)
            kept += 1
        if kept_units:
            kept_paragraphs.append((kind, kept_units))
    final = "\n".join(
        units[0] if kind == "list" else " ".join(units) for kind, units in kept_paragraphs
    )
    return Grounded(
        text=final,
        kept=kept,
        dropped_uncited=uncited,
        dropped_ungrounded=ungrounded,
        unsupported_numbers=unsupported,
        moved_citations=moved,
    )
