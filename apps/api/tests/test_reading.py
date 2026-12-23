"""D81: what the AI reads: whole short documents, more of long ones, and a second look before
"not found" (services/reading.py). Every piece goes through the one permission filter."""

import datetime as dt
import uuid

import pytest

from app.core.config import get_settings
from app.models import Chunk, Document, Workspace
from app.services.permissions import Viewer
from app.services.reading import is_summary_question, read_documents, read_further
from app.services.search import SearchHit

SETTINGS = get_settings().model_copy(update={"READ_WHOLE_DOCUMENTS": True})


async def make_doc(db, ws, title, texts, **kw) -> tuple[Document, list[SearchHit]]:
    doc = Document(
        workspace_id=ws.id,
        version_group_id=uuid.uuid4(),
        title=title,
        original_filename="a.pdf",
        storage_key=uuid.uuid4().hex,
        mime_type="application/pdf",
        size_bytes=1,
        doc_date=dt.date(2026, 1, 5),
        sha256=uuid.uuid4().hex * 2,
        status=kw.pop("status", "published"),
        **kw,
    )
    db.add(doc)
    await db.flush()
    chunks = [
        Chunk(workspace_id=ws.id, document_id=doc.id, chunk_index=i, content=t, embed_text=t,
              page=i + 1, token_count=len(t.split()))
        for i, t in enumerate(texts)
    ]  # fmt: skip
    db.add_all(chunks)
    await db.flush()
    return doc, [SearchHit(c, doc, 0.0, None, None, 0.6) for c in chunks]


@pytest.fixture
async def ws(db_session):
    ws = Workspace(slug=f"read-{uuid.uuid4().hex[:6]}", name="Reading")
    db_session.add(ws)
    await db_session.flush()
    return ws


def ask(ws, role="member"):
    return Viewer(workspace_id=ws.id, role=role)


def text(n: int, words: int = 60) -> str:
    return f"Part {n} says rule{n}. " + " ".join(f"word{n}x{i}" for i in range(words))


async def read(db, ws, question, ranked, budget=1000, viewer=None, **kw):
    return await read_documents(
        db, viewer or ask(ws), question, ranked, asked=[(question, None)], settings=SETTINGS,
        budget=budget, per_document=2, **kw,
    )  # fmt: skip


async def test_a_short_document_is_read_completely_in_page_order(db_session, ws):
    doc, hits = await make_doc(db_session, ws, "Handbook", [text(n) for n in range(5)])
    reading = await read(db_session, ws, "what is rule3", [hits[3]])
    assert [s.page for s in reading.context.sources] == [1, 2, 3, 4, 5]
    assert [s.n for s in reading.context.sources] == [1, 2, 3, 4, 5]
    assert reading.whole == [doc.id] and len(reading.best.sources) == 1


async def test_a_long_document_stays_in_the_budget_and_keeps_the_best_piece(db_session, ws):
    _, hits = await make_doc(db_session, ws, "Long report", [text(n) for n in range(40)])
    reading = await read(db_session, ws, "what is rule20", [hits[20]], budget=700)
    pages = [s.page for s in reading.context.sources]
    assert 21 in pages and 22 in pages and 20 in pages  # with its neighbours
    assert reading.context.tokens <= 700 and reading.whole == []


async def test_other_documents_keep_their_best_piece(db_session, ws):
    _, a = await make_doc(db_session, ws, "Long report", [text(n) for n in range(40)])
    b, (other,) = await make_doc(db_session, ws, "Notice", ["The notice says fifteen days."])
    reading = await read(db_session, ws, "what is rule20", [a[20], a[21], other], budget=700)
    assert b.id in {s.document_id for s in reading.context.sources}


async def test_a_summary_of_a_long_document_sees_every_part(db_session, ws):
    _, hits = await make_doc(db_session, ws, "Long report", [text(n) for n in range(40)])
    reading = await read(db_session, ws, "Summarise the long report", [hits[7]], budget=2000)
    for n in range(40):
        assert f"rule{n}." in reading.context.text
    assert hits[0].chunk.content == text(0)  # the stored text itself is never cut


async def test_reading_further_gives_the_unread_parts_and_then_nothing(db_session, ws):
    _, hits = await make_doc(db_session, ws, "Report", [text(n) for n in range(12)])
    seen: set = set()
    for _ in range(12):
        more = await read_further(
            db_session, ask(ws), [hits[0]], seen, asked=[("rule5", None)], settings=SETTINGS,
            budget=400,
        )  # fmt: skip
        if more is None:
            break
        assert not more.read & seen
        seen |= more.read
    assert seen == {h.chunk.id for h in hits}


@pytest.mark.parametrize(
    "change", [{"status": "draft"}, {"status": "replaced"}, {"visibility": "staff"}]
)
async def test_a_member_never_reads_more_of_a_hidden_document(db_session, ws, change):
    """Even if a hidden document reached the ranking, nothing more of it is loaded."""
    _, hits = await make_doc(db_session, ws, "Hidden", [text(n) for n in range(4)], **change)
    more = await read_further(
        db_session, ask(ws), [hits[0]], set(), asked=[("rule1", None)], settings=SETTINGS,
        budget=1000,
    )  # fmt: skip
    assert more is None
    reading = await read(db_session, ws, "what is rule1", [hits[0]])
    assert {s.page for s in reading.context.sources} == {1}  # only what the caller passed


async def test_another_workspace_is_never_read(db_session, ws):
    other = Workspace(slug=f"oth-{uuid.uuid4().hex[:6]}", name="Other")
    db_session.add(other)
    await db_session.flush()
    _, hits = await make_doc(db_session, other, "Theirs", [text(n) for n in range(4)])
    more = await read_further(
        db_session, ask(ws, "admin"), [hits[0]], set(), asked=[("rule1", None)],
        settings=SETTINGS, budget=1000,
    )  # fmt: skip
    assert more is None


def test_summary_questions():
    yes = ["Summarise the handbook", "give me an overview of it", "What is this document about?"]
    no = ["What is the notice period?", "Which report says 5?"]
    assert all(map(is_summary_question, yes)) and not any(map(is_summary_question, no))
