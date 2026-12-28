"""Splits parsed blocks into chunks for search (SPEC C3) and builds embed_text (SPEC C4).

Rules:
- About `max_tokens` (400) tokens per chunk, with about `overlap_tokens` (60) tokens of
  whole sentences repeated from the end of the previous chunk.
- A chunk never ends in the middle of a sentence. Only a single sentence longer than a whole
  chunk is cut: first at its line breaks (table rows), then between words.
- A chunk never mixes pages, sections or OCR and normal text, so each chunk keeps one page,
  one section and one OCR flag, and a citation can point to the right place. One exception
  (D106): a sentence that is cut by a page break stands complete on both pages.
- D106: a rule and its exception stay together. A chunk that starts with "However, ..." repeats
  the sentence before it; one that starts inside a list repeats the line that opens the list.

Token counts are an estimate (words and punctuation marks). bge-m3's own tokenizer is not
loaded: it would cost memory for a number that only needs to be roughly right.
"""

import datetime as dt
import re
from dataclasses import dataclass, replace

from app.core.logging import get_logger
from app.services.rag.extraction.parsing import Block

log = get_logger("app.services.rag.chunking.chunking")

_TOKEN = re.compile(r"\w+|[^\w\s]")
# End of a sentence: . ! or ? (plus closing quotes/brackets) followed by whitespace.
_CLOSE_QUOTES = "\"'\u201d\u2019)]"  # straight and curly closing quotes, brackets
_OPEN_QUOTES = "(\"'\u201c\u2018["
_SENTENCE_END = re.compile(r"[.!?][\"'\u201d\u2019)\]]*(?=\s)")
# A line break that starts a list item is also a boundary: "- item", "• item", "2. item", "(b) x".
_LIST_BREAK = re.compile(r"\n(?=\s*(?:[-•*▪●]|\(?\d{1,3}[.)]|\(?[a-z][.)])\s)")
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
# A period after these is not the end of a sentence.
_ABBREVIATIONS = {
    "dr", "mr", "mrs", "ms", "prof", "no", "nos", "e.g", "i.e", "vs", "st", "jr", "sr",
    "fig", "sec", "vol", "dept", "approx", "rs", "sl", "s.no", "b.tech", "m.tech", "ph.d",
    "a.m", "p.m", "etc", "govt", "univ", "ref", "max", "min", "est",
}  # fmt: skip
HEADER_SEPARATOR = " · "
_REAL_WORD = re.compile(r"[A-Za-z][A-Za-z'-]{2,}")  # 3+ letters, any case
_WORD_PUNCTUATION = ".,;:!?()[]\"'\u201c\u201d\u2018\u2019"


# D106: a sentence that changes the one before it has no meaning on its own
_EXCEPTION = re.compile(
    r"(?:however|except(?:ion)?s?|provided|unless|otherwise|but|notwithstanding|in such cases?|"
    r"in this case|this (?:rule|limit|does|is|shall|will|may)|these (?:rules|limits)|note)\b",
    re.IGNORECASE,
)
_LIST_ITEM = re.compile(r"\s*(?:[-•*▪●]|\(?\d{1,3}[.)]|\(?[a-z][.)])\s")
_MAX_INTRO_TOKENS = 40
_MAX_BETWEEN_ITEMS = 3  # sentences of one list item; after more of them the list is over


def count_tokens(text: str) -> int:
    return len(_TOKEN.findall(text))


def _ends_with_abbreviation(text: str) -> bool:
    words = text.split()
    if not words:
        return False
    word = words[-1].rstrip(".!?" + _CLOSE_QUOTES).lstrip(_OPEN_QUOTES).lower()
    return word in _ABBREVIATIONS or (len(word) == 1 and word.isalpha())


def split_sentences(text: str) -> list[str]:
    """Sentences, in order. When in doubt it does NOT split (merging two sentences is
    harmless; cutting one in half is what C3 forbids)."""
    sentences: list[str] = []
    for paragraph in _PARAGRAPH_BREAK.split(text):
        for part in _LIST_BREAK.split(paragraph):
            start = 0
            for match in _SENTENCE_END.finditer(part):
                end = match.end()
                rest = part[end:].lstrip()
                if not rest:
                    break
                nxt = rest[0]
                if not (nxt.isupper() or nxt.isdigit() or nxt in _OPEN_QUOTES + "•-*▪●"):
                    continue
                if _ends_with_abbreviation(part[start : match.start() + 1]):
                    continue
                sentences.append(part[start:end].strip())
                start = end
            tail = part[start:].strip()
            if tail:
                sentences.append(tail)
    return [s for s in sentences if s]


@dataclass(frozen=True)
class _Unit:
    text: str
    tokens: int
    new_block: bool  # first unit of a block: joined with a line break, not a space
    title: str | None = None  # D80: the title row of the table this unit is a row of
    intro: str | None = None  # D106: "Leave is given for:", the line above this list item


def _split_long(sentence: str, max_tokens: int) -> list[str]:
    """Last resort for one sentence longer than a chunk: cut at line breaks, then words."""
    pieces: list[str] = []
    current: list[str] = []
    for line in sentence.split("\n"):
        candidate = "\n".join([*current, line])
        if current and count_tokens(candidate) > max_tokens:
            pieces.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        pieces.append("\n".join(current))

    result: list[str] = []
    for piece in pieces:
        if count_tokens(piece) <= max_tokens:
            result.append(piece)
            continue
        words: list[str] = []
        for word in piece.split():
            if words and count_tokens(" ".join([*words, word])) > max_tokens:
                result.append(" ".join(words))
                words = []
            words.append(word)
        if words:
            result.append(" ".join(words))
    return result


def _units(blocks: list[Block], max_tokens: int) -> list[_Unit]:
    units = []
    for block in blocks:
        first = True
        for sentence in split_sentences(block.text):
            pieces = (
                [sentence]
                if count_tokens(sentence) <= max_tokens
                else _split_long(sentence, max_tokens)
            )
            for piece in pieces:
                units.append(_Unit(piece, count_tokens(piece), first, block.table_title))
                first = False
    return units


def _with_intros(units: list[_Unit]) -> list[_Unit]:
    """Every list item gets the line that opens its list."""
    out: list[_Unit] = []
    intro: str | None = None
    between = 0
    for unit in units:
        if unit.text.rstrip().endswith(":") and unit.tokens <= _MAX_INTRO_TOKENS:
            intro, between = unit.text, 0
        elif _LIST_ITEM.match(unit.text):
            between = 0
            unit = replace(unit, intro=intro)
        else:
            between += 1
            if between > _MAX_BETWEEN_ITEMS:
                intro = None
        out.append(unit)
    return out


def _over_page_breaks(blocks: list[Block], max_tokens: int) -> list[Block]:
    """D106: a sentence that starts at the end of a page and ends on the next one is written
    out on both pages, so neither piece has half a rule. An exception at the top of a page
    ("However, ...") gets the sentence it changes."""
    out = list(blocks)
    for i in range(len(blocks) - 1):
        a, b = out[i], out[i + 1]
        if a.page is None or b.page != a.page + 1 or a.is_table_row or b.is_table_row:
            continue
        if (a.section, a.is_ocr) != (b.section, b.is_ocr) or not a.text or not b.text:
            continue
        last, first = split_sentences(a.text)[-1:], split_sentences(b.text)[:1]
        if not last or not first or count_tokens(last[0] + first[0]) > max_tokens // 2:
            continue
        rest = b.text.lstrip()[len(first[0]) :]
        if not _ENDS.search(last[0]) and first[0][0].islower():
            whole = f"{last[0]} {first[0]}"
            out[i] = replace(a, text=a.text.rstrip()[: -len(last[0])] + whole)
            out[i + 1] = replace(b, text=whole + rest)
        elif _EXCEPTION.match(first[0]):
            out[i] = replace(a, text=f"{a.text.rstrip()} {first[0]}")
            out[i + 1] = replace(b, text=f"{last[0]} {b.text.lstrip()}")
    return out


_ENDS = re.compile(r"[.!?:;][\"'\u201d\u2019)\]]*$")


@dataclass(frozen=True)
class ChunkDraft:
    content: str
    page: int | None
    section: str | None
    token_count: int
    is_ocr: bool = False  # text read by OCR from a scanned page (may contain small errors)
    # SPEC D9: one table row on its own (also inside a normal chunk); embedded with the
    # table's column names next to the title, so a question about one row finds it.
    is_table_row: bool = False
    table_header: str | None = None
    table_title: str | None = None  # D80: "Even Semester - AY 2026-27"


def _join(units: list[_Unit]) -> str:
    out = units[0].text
    if units[0].title:  # D80: a chunk that starts inside a table repeats the table's title
        out = f"{units[0].title}\n{out}"
    elif units[0].intro:
        out = f"{units[0].intro}\n{out}"
    for unit in units[1:]:
        out += ("\n" if unit.new_block else " ") + unit.text
    return out


def _pack(units: list[_Unit], max_tokens: int, overlap_tokens: int) -> list[list[_Unit]]:
    chunks: list[list[_Unit]] = []
    current: list[_Unit] = []
    size = 0
    for unit in units:
        if current and size + unit.tokens > max_tokens:
            chunks.append(current)
            # Overlap: whole sentences from the end of the chunk, up to overlap_tokens.
            tail: list[_Unit] = []
            tail_size = 0
            for previous in reversed(current):
                if tail_size + previous.tokens > overlap_tokens:
                    break
                tail.insert(0, previous)
                tail_size += previous.tokens
            if not tail and _EXCEPTION.match(unit.text) and not current[-1].title:
                tail, tail_size = [current[-1]], current[-1].tokens  # D106: the rule it changes
            if tail_size + unit.tokens > max_tokens:
                tail, tail_size = [], 0
            current, size = tail, tail_size
        current.append(unit)
        size += unit.tokens
    if current:
        chunks.append(current)
    return chunks


def chunk_blocks(
    blocks: list[Block],
    *,
    max_tokens: int = 400,
    overlap_tokens: int = 60,
    min_words: int = 12,
    table_rows: bool = True,
) -> list[ChunkDraft]:
    """table_rows: also one chunk per table row, after the normal chunks (SPEC D9)."""
    row_blocks = blocks
    blocks = _over_page_breaks(blocks, max_tokens)
    # Runs of consecutive blocks with the same page, section and OCR flag.
    runs: list[list[Block]] = []
    for block in blocks:
        key = (block.page, block.section, block.is_ocr)
        if runs and (runs[-1][0].page, runs[-1][0].section, runs[-1][0].is_ocr) == key:
            runs[-1].append(block)
        else:
            runs.append([block])

    drafts: list[ChunkDraft] = []
    for run in runs:
        for group in _pack(_with_intros(_units(run, max_tokens)), max_tokens, overlap_tokens):
            content = _join(group)
            drafts.append(
                ChunkDraft(
                    content=content,
                    page=run[0].page,
                    section=run[0].section,
                    token_count=count_tokens(content),
                    is_ocr=run[0].is_ocr,
                )
            )
    chunks = merge_small_chunks(drafts, min_words=min_words)
    if table_rows:
        chunks += [
            ChunkDraft(
                content=b.text,
                page=b.page,
                section=b.section,
                token_count=count_tokens(b.text),
                is_ocr=b.is_ocr,
                is_table_row=True,
                table_header=b.table_header,
                table_title=b.table_title,
            )
            for b in row_blocks
            if b.is_table_row and b.text.strip()
        ]
    return chunks


def count_real_words(text: str) -> int:
    """Words of 3+ letters (any case) and numbers. Logo and stamp junk like "Ww", "a"", "|"
    does not count."""
    count = 0
    for token in text.split():
        word = token.strip(_WORD_PUNCTUATION)
        if any(ch.isdigit() for ch in word) or _REAL_WORD.fullmatch(word):
            count += 1
    return count


def _with_its_heading(small: ChunkDraft, section: str | None) -> str:
    """D85: a small piece that joins another section brings its own heading along: "Refund" /
    "Not possible." must not read as a line of the next section."""
    heading = small.section
    if not heading or heading == section or heading in small.content:
        return small.content
    return f"{heading}\n{small.content}"


def _merged(first: ChunkDraft, second: ChunkDraft, section: str | None) -> ChunkDraft:
    content = f"{_with_its_heading(first, section)}\n{_with_its_heading(second, section)}"
    return ChunkDraft(
        content=content,
        page=first.page,
        section=section,
        token_count=count_tokens(content),
        is_ocr=first.is_ocr or second.is_ocr,
    )


def merge_small_chunks(drafts: list[ChunkDraft], *, min_words: int = 12) -> list[ChunkDraft]:
    """No chunk with fewer than `min_words` real words (a letterhead line, a logo, a lone
    title): it joins the next chunk on the same page, or the previous one if it is the
    page's last. A PDF page with fewer than `min_words` real words in total is skipped and
    logged. The bigger chunk keeps its section. Word files have no pages: never skipped."""
    pages: list[list[ChunkDraft]] = []
    for draft in drafts:
        if pages and pages[-1][0].page == draft.page:
            pages[-1].append(draft)
        else:
            pages.append([draft])

    result: list[ChunkDraft] = []
    for page in pages:
        number = page[0].page
        if number is not None and sum(count_real_words(c.content) for c in page) < min_words:
            log.info("page_skipped_too_little_text", page=number, min_words=min_words)
            continue
        kept: list[ChunkDraft] = []
        carry: ChunkDraft | None = None
        for draft in page:
            if carry is not None:  # a small chunk joins the next one (which keeps its section)
                draft = _merged(carry, draft, draft.section)
                carry = None
            if count_real_words(draft.content) < min_words:
                carry = draft
            else:
                kept.append(draft)
        if carry is not None:
            if kept:  # the page's last chunk was small: it joins the previous one
                kept[-1] = _merged(kept[-1], carry, kept[-1].section)
            else:  # only possible for a Word file (no page total check)
                kept.append(carry)
        result.extend(kept)
    return result


def build_header(title: str, doc_date: dt.date | None, section: str | None) -> str:
    """'Title · YYYY-MM-DD · Section'; a missing date or section is left out."""
    parts = [title.strip()]
    if doc_date is not None:
        parts.append(doc_date.isoformat())
    if section:
        parts.append(section.strip())
    return HEADER_SEPARATOR.join(parts)


def build_embed_text(
    title: str,
    doc_date: dt.date | None,
    section: str | None,
    content: str,
    table_header: str | None = None,
    table_title: str | None = None,
) -> str:
    """Header line + content; a table row (SPEC D9) also gets "Table columns: ..." and its
    table's title in the header line (D80)."""
    header = build_header(title, doc_date, section)
    if table_title:
        header += HEADER_SEPARATOR + table_title
    if table_header:
        return f"{header}\nTable columns: {table_header}\n{content}"
    return f"{header}\n{content}"
