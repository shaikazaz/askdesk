"""Not a dead end (SPEC D12): a clarifying question for a too-vague question, and the
closest documents when nothing was found.

- Closest documents: up to 3 different documents from the asker's own search results
  (already through the permission filter), only if their best chunk is at least
  SUGGEST_MIN_SIMILARITY close: off-topic questions ("cricket world cup") get none.
- Too vague: at most 1 content word (generic words like "list", "rule", "date" don't count)
  and no number: "exam?", "holiday list", "attendance rule". "When is the DBMS exam?" is
  not vague. When such a question would end as "not found", AskDesk asks which document or
  topic is meant instead.
Both need no LLM call.
"""

import re

from app.services.rag.query.query_text import HINGLISH_STOP_WORDS
from app.services.rag.retrieval.search import SearchHit

MAX_SUGGESTIONS = 3
_WORD = re.compile(r"[A-Za-z]{2,}")
_ENGLISH = (
    "what which when where who whom whose why how is are was were be been am the a an of "
    "for to in on at by about from with and or me my our we us i you your it its this "
    "that these those do does did can could will would should shall tell please any there "
    "here give show know want need get"
)
_ENGLISH_STOP = frozenset(_ENGLISH.split())
_GENERIC_WORDS = (
    "list lists rule rules detail details info information date dates day days time timing "
    "timings schedule policy form forms update updates news about related regarding"
)
_GENERIC = frozenset(_GENERIC_WORDS.split())

# 9D ST14: the closest documents are shown once, as buttons under the answer (the text
# used to list them too).
CLARIFY_MESSAGE = (
    "Your question is quite short, so I'm not sure what you need. Is it about one of the "
    "documents below? Please ask again with a few more words: what you want to know, and "
    "about which exam, date or document."
)


def is_vague(question: str) -> bool:
    if re.search(r"\d", question):
        return False
    words = [
        w.lower()
        for w in _WORD.findall(question)
        if w.lower() not in _ENGLISH_STOP
        and w.lower() not in HINGLISH_STOP_WORDS
        and w.lower() not in _GENERIC
    ]
    return len(words) <= 1


def closest_documents(hits: list[SearchHit], *, min_similarity: float) -> list[dict]:
    """Up to 3 documents, best first: title, date and the chunk to open (no chunk text)."""
    out: list[dict] = []
    seen: set = set()
    for hit in hits:
        if hit.document.id in seen:
            continue
        if hit.similarity is None or hit.similarity < min_similarity:
            continue
        seen.add(hit.document.id)
        out.append(
            {
                "document_id": str(hit.document.id),
                "chunk_id": str(hit.chunk.id),
                "title": hit.document.title,
                "doc_date": hit.document.doc_date.isoformat() if hit.document.doc_date else None,
                "page": hit.chunk.page,
            }
        )
        if len(out) == MAX_SUGGESTIONS:
            break
    return out


def clarify_message(suggestions: list[dict]) -> str:
    return CLARIFY_MESSAGE
