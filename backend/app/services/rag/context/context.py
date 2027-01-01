"""Context builder (SPEC D4): the sources block the answer prompt is built from.

- Removes duplicates: a chunk whose text (ignoring case, spaces and punctuation) equals or
  sits inside an already chosen chunk is skipped.
- Keeps to a token budget (6000 by default): label + text of every source must fit.
  A source that does not fit is skipped and smaller ones after it may still fit.
- At most `max_per_document` chunks of one document (the best-ranked ones), and at most
  `max_sources` sources: given the whole ranked candidate list, a long document can't
  crowd out short circulars (owner, 2026-12-16).
- Labels each source "[S1] Title · YYYY-MM-DD · page 3" (section when there is no page),
  with "(scanned text, may contain small errors)" for OCR text (chunks.is_ocr).
- Source text is data: tags that could close the <sources> block and [S#]-like markers
  inside the text are neutralised, so a document can't fake the prompt's structure.
"""

import datetime as dt
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.services.documents.profiles import AppliesTo, applies_label, applies_of, audience
from app.services.rag.chunking.chunking import count_tokens
from app.services.rag.retrieval.search import SearchHit

OCR_NOTE = "(scanned text, may contain small errors)"
_NORMALIZE = re.compile(r"[\W_]+")
_TAG = re.compile(r"</?\s*sources?\s*>", re.IGNORECASE)
_MARKER = re.compile(r"\[\s*S\s*(\d+)\s*\]", re.IGNORECASE)


@dataclass(frozen=True)
class Source:
    n: int
    chunk_id: uuid.UUID | None  # None for the document catalog (SPEC D13)
    document_id: uuid.UUID | None
    title: str
    doc_date: str | None  # ISO date
    page: int | None
    section: str | None
    is_ocr: bool
    content: str
    label: str  # "[S1] Title · 2025-07-16 · page 3"
    kind: str = "chunk"  # "chunk" | "catalog"
    applies: AppliesTo = field(default_factory=AppliesTo)  # 9E E1: who the document is for

    def citation(self) -> dict:
        """What is saved with the message and sent to the browser (no chunk text). The
        catalog has no chunk to open, so its citation carries its own text: the titles of
        documents this asker may see (SPEC D13)."""
        if self.kind == "catalog":
            return {
                "n": self.n,
                "marker": f"S{self.n}",
                "chunk_id": None,
                "document_id": None,
                "title": self.title,
                "doc_date": self.doc_date,
                "page": None,
                "section": None,
                "is_ocr": False,
                "kind": "catalog",
                "content": self.content,
            }
        return {
            "n": self.n,
            "marker": f"S{self.n}",
            "chunk_id": str(self.chunk_id),
            "document_id": str(self.document_id),
            "title": self.title,
            "doc_date": self.doc_date,
            "page": self.page,
            "section": self.section,
            "is_ocr": self.is_ocr,
            "academic_year": academic_year(self.doc_date),  # 9C2 ST7
            "applies_to": applies_label(self.applies),  # 9E E1: "For ECE, 2nd year" or None
        }


def academic_year(doc_date: str | None) -> str | None:
    """9C2 ST7: "AY 2025-26" for a document dated 2025-07-01 .. 2026-06-30 (Indian academic
    years start in July), computed in code so the chat can say "From AY 2025-26" on last
    year's documents (only the prompt knew it before)."""
    if not doc_date:
        return None
    try:
        day = dt.date.fromisoformat(doc_date)
    except ValueError:
        return None
    start = day.year if day.month >= 7 else day.year - 1
    return f"AY {start}-{(start + 1) % 100:02d}"


@dataclass(frozen=True)
class Context:
    sources: list[Source]
    text: str  # the block placed inside <sources> ... </sources>
    tokens: int

    def by_number(self) -> dict[int, Source]:
        return {s.n: s for s in self.sources}


def make_label(
    n: int,
    title: str,
    doc_date: str | None,
    page: int | None,
    section: str | None,
    is_ocr: bool,
    applies: AppliesTo | None = None,
) -> str:
    # 9C2 AN9: titles and sections are cleaned like the source text: a title with "[S2]" or
    # a <tag> must not add a citation marker or an instruction to the prompt.
    parts = [clean_source_text(title) or "Untitled", doc_date or "no date"]
    if page is not None:
        parts.append(f"page {page}")
    elif section:
        parts.append(f"section {clean_source_text(section)}")
    if applies is not None and not applies.everyone:
        parts.append(f"for {audience(applies)} only")  # 9E E1
    label = f"[S{n}] " + " · ".join(parts)
    return f"{label} {OCR_NOTE}" if is_ocr else label


def clean_source_text(text: str) -> str:
    text = _TAG.sub("[tag removed]", text)
    return _MARKER.sub(lambda m: f"(S{m.group(1)})", text).strip()


def _key(text: str) -> str:
    return _NORMALIZE.sub(" ", text.lower()).strip()


def _says_nothing_new(key: str, others: Sequence[str]) -> bool:
    """D106: every word and number of this piece is in one other piece of the same document, and
    nearly always in the same order: the overlap of two pieces, or a passage read twice."""
    words = key.split()
    runs = {tuple(words[i : i + 4]) for i in range(len(words) - 3)}
    if len(runs) < 8:
        return False  # too short to judge: "fee rs 500"
    for other in others:
        there = other.split()
        if set(words) <= set(there):
            same = {tuple(there[i : i + 4]) for i in range(len(there) - 3)}
            if len(runs & same) >= 0.8 * len(runs):
                return True
    return False


def build_context(
    hits: Sequence[SearchHit],
    *,
    budget: int = 6000,
    max_sources: int | None = None,
    max_per_document: int | None = None,
    keep_all: bool = False,
) -> Context:
    """hits: best first. None = no limit. keep_all (D89): also a piece that stands in another
    one: code cites every row by its own piece."""
    chosen: list[Source] = []
    keys: list[str] = []
    per_document: dict = {}
    used = 0
    for hit in hits:
        if max_sources is not None and len(chosen) >= max_sources:
            break
        key = _key(hit.chunk.content)
        # 9C2 AN8: whole words: "fee rs 500" is not part of "fee rs 5000"
        if not key or (not keep_all and any(f" {key} " in f" {k} " for k in keys)):
            continue  # duplicate (or part of a source we already have)
        own = [k for k, s in zip(keys, chosen, strict=True) if s.document_id == hit.document.id]
        if not keep_all and _says_nothing_new(key, own):
            continue
        if max_per_document is not None and (
            per_document.get(hit.document.id, 0) >= max_per_document
        ):
            continue  # this document already has its best chunks in the context
        n = len(chosen) + 1
        doc_date = hit.document.doc_date.isoformat() if hit.document.doc_date else None
        applies = applies_of(getattr(hit.document, "applies_to", None))
        label = make_label(
            n,
            hit.document.title,
            doc_date,
            hit.chunk.page,
            hit.chunk.section,
            hit.chunk.is_ocr,
            applies,
        )
        content = clean_source_text(hit.chunk.content)
        cost = count_tokens(label) + count_tokens(content)
        if used + cost > budget:
            continue
        used += cost
        keys.append(key)
        per_document[hit.document.id] = per_document.get(hit.document.id, 0) + 1
        chosen.append(
            Source(
                n=n,
                chunk_id=hit.chunk.id,
                document_id=hit.document.id,
                title=hit.document.title,
                doc_date=doc_date,
                page=hit.chunk.page,
                section=hit.chunk.section,
                is_ocr=hit.chunk.is_ocr,
                content=content,
                label=label,
                applies=applies,
            )
        )
    text = "\n\n".join(f"{s.label}\n{s.content}" for s in chosen)
    return Context(sources=chosen, text=text, tokens=used)


def add_catalog(context: Context, text: str, today_iso: str, title: str) -> Context:
    """The document catalog as one more source, numbered after the chunks (SPEC D13)."""
    n = len(context.sources) + 1
    label = f"[S{n}] {title} · {today_iso} · list of documents"
    content = clean_source_text(text)
    source = Source(
        n=n,
        chunk_id=None,
        document_id=None,
        title=title,
        doc_date=today_iso,
        page=None,
        section=None,
        is_ocr=False,
        content=content,
        label=label,
        kind="catalog",
    )
    return Context(
        sources=[*context.sources, source],
        text=(context.text + "\n\n" if context.text else "") + f"{label}\n{content}",
        tokens=context.tokens + count_tokens(label) + count_tokens(content),
    )
