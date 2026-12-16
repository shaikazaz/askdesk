"""Context builder (SPEC D4): the sources block the answer prompt is built from.

- Removes duplicates: a chunk whose text (ignoring case, spaces and punctuation) equals or
  sits inside an already chosen chunk is skipped.
- Keeps to a token budget (6000 by default): label + text of every source must fit.
  A source that does not fit is skipped and smaller ones after it may still fit.
- Labels each source "[S1] Title · YYYY-MM-DD · page 3" (section when there is no page),
  with "(scanned text, may contain small errors)" for OCR text (chunks.is_ocr).
- Source text is data: tags that could close the <sources> block and [S#]-like markers
  inside the text are neutralised, so a document can't fake the prompt's structure.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.ingest.chunking import count_tokens
from app.services.search import SearchHit

OCR_NOTE = "(scanned text, may contain small errors)"
_NORMALIZE = re.compile(r"[\W_]+")
_TAG = re.compile(r"</?\s*sources?\s*>", re.IGNORECASE)
_MARKER = re.compile(r"\[\s*S\s*(\d+)\s*\]", re.IGNORECASE)


@dataclass(frozen=True)
class Source:
    n: int
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    doc_date: str | None  # ISO date
    page: int | None
    section: str | None
    is_ocr: bool
    content: str
    label: str  # "[S1] Title · 2025-07-16 · page 3"

    def citation(self) -> dict:
        """What is saved with the message and sent to the browser (no chunk text)."""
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
        }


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
) -> str:
    parts = [title.strip() or "Untitled", doc_date or "no date"]
    if page is not None:
        parts.append(f"page {page}")
    elif section:
        parts.append(f"section {section.strip()}")
    label = f"[S{n}] " + " · ".join(parts)
    return f"{label} {OCR_NOTE}" if is_ocr else label


def clean_source_text(text: str) -> str:
    text = _TAG.sub("[tag removed]", text)
    return _MARKER.sub(lambda m: f"(S{m.group(1)})", text).strip()


def _key(text: str) -> str:
    return _NORMALIZE.sub(" ", text.lower()).strip()


def build_context(hits: Sequence[SearchHit], *, budget: int = 6000) -> Context:
    chosen: list[Source] = []
    keys: list[str] = []
    used = 0
    for hit in hits:
        key = _key(hit.chunk.content)
        if not key or any(key == k or key in k for k in keys):
            continue  # duplicate (or part of a source we already have)
        n = len(chosen) + 1
        doc_date = hit.document.doc_date.isoformat() if hit.document.doc_date else None
        label = make_label(
            n,
            hit.document.title,
            doc_date,
            hit.chunk.page,
            hit.chunk.section,
            hit.chunk.is_ocr,
        )
        content = clean_source_text(hit.chunk.content)
        cost = count_tokens(label) + count_tokens(content)
        if used + cost > budget:
            continue
        used += cost
        keys.append(key)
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
            )
        )
    text = "\n\n".join(f"{s.label}\n{s.content}" for s in chosen)
    return Context(sources=chosen, text=text, tokens=used)
