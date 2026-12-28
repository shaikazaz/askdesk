"""Can I trust this source? (Prompt 8B, 7.7) Hints on citations, from what AskDesk knows:

- changed_by:    the answer itself says a newer cited document changed this one: a sentence
                 with "changed / revised / corrected / postponed / instead of ..." cites both,
                 and this source has the older document date. The newest cited document in
                 that sentence is named ("Changed by Circular 15 · 2026-12-11").
- newer_version: a newer PUBLISHED version of this document exists (same version group) that
                 the asker may see. Members normally never cite a replaced version; this
                 matters for staff previewing drafts and for answers saved before a publish.
Both are only hints for the chips; the answer text is never changed here.
"""

import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document
from app.services.authentication.permissions import Viewer, document_filter
from app.services.documents.library import changed_by
from app.services.rag.grounding.grounding import split_sentences

CHANGE_WORDS = re.compile(
    r"\b(chang\w*|revis\w*|correct\w*|corrigendum|amend\w*|replac\w*|postpon\w*|updat\w*|"
    r"instead|earlier|previously|was printed|no longer|moved|resched\w*)\b",
    re.IGNORECASE,
)
_MARKER = re.compile(r"\[S(\d+)\]")


def changed_by_hints(text: str, citations: list[dict]) -> dict[int, dict]:
    """{n: {"title", "doc_date"}} for each older cited source the answer says was changed."""
    by_n = {c["n"]: c for c in citations if c.get("doc_date") and c.get("kind") != "catalog"}
    hints: dict[int, dict] = {}
    for line in text.splitlines():
        for sentence in split_sentences(line):
            if not CHANGE_WORDS.search(_MARKER.sub("", sentence)):
                continue
            cited = {int(n) for n in _MARKER.findall(sentence)} & set(by_n)
            if len(cited) < 2:
                continue
            newest = max(cited, key=lambda n: by_n[n]["doc_date"])
            for n in cited:
                if by_n[n]["doc_date"] < by_n[newest]["doc_date"] and n not in hints:
                    hints[n] = {
                        "title": by_n[newest]["title"],
                        "doc_date": by_n[newest]["doc_date"],
                    }
    return hints


async def newer_versions(
    session: AsyncSession, viewer: Viewer, document_ids: list[uuid.UUID], *, preview: bool
) -> dict[uuid.UUID, dict]:
    """{document_id: {"title", "doc_date"}} of a newer published version the viewer may see."""
    if not document_ids:
        return {}
    cited = (
        await session.execute(
            select(Document.id, Document.version_group_id, Document.version).where(
                Document.id.in_(document_ids), Document.workspace_id == viewer.workspace_id
            )
        )
    ).all()
    groups = {g for _, g, _ in cited}
    newer = (
        await session.execute(
            select(
                Document.version_group_id, Document.version, Document.title, Document.doc_date
            ).where(
                Document.version_group_id.in_(groups),
                Document.status == "published",
                document_filter(viewer, preview_drafts=preview),
            )
        )
    ).all()
    out: dict[uuid.UUID, dict] = {}
    for doc_id, group, version in cited:
        later = [n for n in newer if n.version_group_id == group and n.version > version]
        if later:
            best = max(later, key=lambda n: n.version)
            out[doc_id] = {
                "title": best.title,
                "doc_date": best.doc_date.isoformat() if best.doc_date else None,
            }
    return out


async def annotate_citations(
    session: AsyncSession, viewer: Viewer, text: str, citations: list[dict], *, preview: bool
) -> list[dict]:
    hints = changed_by_hints(text, citations)
    ids = [uuid.UUID(c["document_id"]) for c in citations if c.get("document_id")]
    versions = await newer_versions(session, viewer, ids, preview=preview)
    amended = await changed_by(session, viewer, ids, preview=preview)  # D84: said by staff
    out = []
    for c in citations:
        extra = {}
        said = amended.get(uuid.UUID(c["document_id"])) if c.get("document_id") else None
        if said or c["n"] in hints:
            extra["changed_by"] = said or hints[c["n"]]
        newer = versions.get(uuid.UUID(c["document_id"])) if c.get("document_id") else None
        if newer:
            extra["newer_version"] = newer
        out.append(c | extra)
    return out
