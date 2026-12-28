"""D81, D100: what the AI reads: whole short documents, the closest parts and rows of long ones
(services/rag/context/reading.py). Every piece goes through the one permission filter."""

import datetime as dt
import uuid

import pytest

from app.core.config import get_settings
from app.models import Chunk, Document, Workspace
from app.services.authentication.permissions import Viewer
from app.services.rag.context.reading import (
    is_summary_question,
    months_in,
    read_documents,
    row_values,
)
from app.services.rag.retrieval.search import SearchHit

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
    _, hits = await make_doc(db_session, ws, "Handbook", [text(n) for n in range(5)])
    reading = await read(db_session, ws, "what is rule3", [hits[3]])
    assert [s.page for s in reading.context.sources] == [1, 2, 3, 4, 5]
    assert [s.n for s in reading.context.sources] == [1, 2, 3, 4, 5]
    assert len(reading.best.sources) == 1


async def test_a_long_document_stays_in_the_budget_and_keeps_the_best_piece(db_session, ws):
    _, hits = await make_doc(db_session, ws, "Long report", [text(n) for n in range(40)])
    reading = await read(db_session, ws, "what is rule20", [hits[20]], budget=700)
    pages = [s.page for s in reading.context.sources]
    assert 21 in pages and 22 in pages and 20 in pages  # with its neighbours
    assert reading.context.tokens <= 700 and len(pages) < 40


async def test_other_documents_keep_their_best_piece(db_session, ws):
    _, a = await make_doc(db_session, ws, "Long report", [text(n) for n in range(40)])
    b, (other,) = await make_doc(db_session, ws, "Notice", ["The notice says fifteen days."])
    reading = await read(db_session, ws, "what is rule20", [a[20], a[21], other], budget=700)
    assert b.id in {s.document_id for s in reading.context.sources}


async def test_a_long_document_leaves_places_for_the_others(db_session, ws):
    _, long = await make_doc(db_session, ws, "Long report", [text(n, 5) for n in range(60)])
    others = [
        (await make_doc(db_session, ws, f"Notice {i}", [f"Notice {i} says rule{i} too."]))
        for i in range(4)
    ]
    ranked = [long[1], *(hits[0] for _, hits in others)]
    reading = await read(db_session, ws, "what is rule1 rule2 rule3", ranked, budget=6000)
    assert {doc.id for doc, _ in others} <= {s.document_id for s in reading.context.sources}


async def test_a_summary_of_a_long_document_sees_every_part(db_session, ws):
    _, hits = await make_doc(db_session, ws, "Long report", [text(n) for n in range(40)])
    reading = await read(db_session, ws, "Summarise the long report", [hits[7]], budget=2000)
    for n in range(40):
        assert f"rule{n}." in reading.context.text
    assert hits[0].chunk.content == text(0)  # the stored text itself is never cut


async def with_rows(db, ws, months, offices=None) -> list[SearchHit]:
    """A long document with one table; every row is also a chunk of its own, as ingest makes it."""
    offices = offices or {n: f"Office {n}" for n in range(3)}
    rows = [
        f"Event: Meeting {m:02}-{d:02}, Office: {offices[d % 3]}, Date: {d:02}.{m:02}.2026"
        for m in months
        for d in range(1, 29)
    ]
    doc, _ = await make_doc(db, ws, "Year plan", ["Intro.", "\n".join(rows)])
    chunks = [
        Chunk(
            workspace_id=ws.id,
            document_id=doc.id,
            chunk_index=10 + i,
            content=row,
            page=2,
            embed_text=f"Year plan \u00b7 Events\nTable columns: Event, Office, Date\n{row}",
            token_count=30,
        )
        for i, row in enumerate(rows)
    ]
    db.add_all(chunks)
    await db.flush()
    return [SearchHit(c, doc, 0.0, None, None, 0.6) for c in chunks]


async def test_rows_are_written_short_with_the_columns_once(db_session, ws):
    hits = await with_rows(db_session, ws, [8])
    reading = await read(db_session, ws, "When is Meeting 08-07?", [hits[6]], budget=3000)
    text = reading.context.text
    assert text.count("Table columns: Event | Office | Date") == 1
    assert "Meeting 08-07 | Office 1 | 07.08.2026" in text
    assert "Event: Meeting 08-07" not in text


def test_two_dates_in_one_cell_are_the_first_and_the_last_day():
    line = "Event: Mid Exams, Date: 05.10.2026 08.10.2026, Day: Monday Thursday"
    assert row_values(line, ["Event", "Date", "Day"]) == (
        "Mid Exams | 05.10.2026 to 08.10.2026 | Monday to Thursday"
    )
    assert row_values("The exams are on Monday.", ["Event", "Date", "Day"]) is None


async def test_a_month_in_the_question_brings_every_row_of_that_month(db_session, ws):
    hits = await with_rows(db_session, ws, range(1, 13))
    asked = "Which meetings are in September 2026?"
    reading = await read(db_session, ws, asked, [hits[0]], budget=3000)
    assert all(f"Meeting 09-{d:02} |" in reading.context.text for d in range(1, 29))
    assert reading.context.tokens <= 3000


@pytest.mark.parametrize(
    "change", [{"status": "draft"}, {"status": "replaced"}, {"visibility": "staff"}]
)
async def test_a_member_never_reads_more_of_a_hidden_document(db_session, ws, change):
    """Even if a hidden document reached the ranking, nothing of it is read."""
    _, hits = await make_doc(db_session, ws, "Hidden", [text(n) for n in range(4)], **change)
    reading = await read(db_session, ws, "what is rule1", [hits[0]])
    assert reading.context.sources == []  # and the piece in the ranking is not shown either


async def test_another_workspace_is_never_read(db_session, ws):
    other = Workspace(slug=f"oth-{uuid.uuid4().hex[:6]}", name="Other")
    db_session.add(other)
    await db_session.flush()
    _, hits = await make_doc(db_session, other, "Theirs", [text(n) for n in range(4)])
    reading = await read(db_session, ws, "what is rule1", [hits[0]], viewer=ask(ws, "admin"))
    assert reading.context.sources == []  # and the piece in the ranking is not shown either


def test_summary_questions():
    yes = ["Summarise the handbook", "give me an overview of it", "What is this document about?"]
    no = ["What is the notice period?", "Which report says 5?"]
    assert all(map(is_summary_question, yes)) and not any(map(is_summary_question, no))


# --- D102: rows that the question names, month ranges, best matches first ---------------------


@pytest.mark.parametrize(
    ("question", "months"),
    [
        ("events between August and December 2026", {8, 9, 10, 11, 12}),
        ("from November 2026 to February 2027", {11, 12, 1, 2}),
        ("Sept - Oct", {9, 10}),
        ("in August and December", {8, 12}),
        ("from 3 August 2026 to 30 November 2026", {8, 11}),
    ],
)
def test_months_of_a_range(question, months):
    assert months_in(question) == months


async def test_the_best_match_comes_before_the_rows_of_a_named_month(db_session, ws):
    hits = await with_rows(db_session, ws, [8, 9, 10])
    best = hits[40]  # in September; the question also names August
    question = "What is on in August, and when is Meeting 09-13?"
    reading = await read(db_session, ws, question, [hits[0], hits[1], hits[2], hits[3], best])
    assert "Meeting 09-13" in reading.context.text


@pytest.mark.parametrize(
    "question",
    [
        "List all meetings of Office North Wing",
        "Which meetings does the north wing hold?",  # without the word of the column
    ],
)
async def test_the_rows_of_a_named_group_are_complete_and_alone(db_session, ws, question):
    names = {0: "Office North Wing", 1: "Office South Wing", 2: "Office of Sports"}
    hits = await with_rows(db_session, ws, [8, 9, 10], offices=names)
    reading = await read(db_session, ws, question, [hits[1]], budget=700)
    text = reading.context.text
    wanted = [h.chunk.content for h in hits if "North" in h.chunk.content]
    assert text.count("Office North Wing") == len(wanted) > 10
    assert "South Wing" not in text and "Office of Sports" not in text
    assert f"({len(wanted)} rows)" in reading.notes[0]


async def test_rows_with_a_quoted_term(db_session, ws):
    hits = await with_rows(db_session, ws, [8, 9, 10])
    reading = await read(
        db_session, ws, 'Which events have "09-2" in the name?', [hits[0]], budget=700
    )
    assert reading.context.text.count("Meeting 09-2") == 9  # 09-20 to 09-28
    assert "Meeting 08" not in reading.context.text


async def test_one_named_row_hides_no_other_row(db_session, ws):
    hits = await with_rows(db_session, ws, [8])
    question = 'What comes after "Meeting 08-07"?'
    reading = await read(db_session, ws, question, hits[6:9], budget=600)
    assert "Meeting 08-07" in reading.context.text and "Meeting 08-08" in reading.context.text
    assert reading.notes == []


async def test_no_note_when_not_every_row_fits(db_session, ws):
    names = dict.fromkeys(range(3), "Office North Wing")
    hits = await with_rows(db_session, ws, [8, 9, 10], offices=names)
    reading = await read(db_session, ws, "all of Office North Wing", [hits[0]], budget=400)
    assert reading.notes == []


async def test_a_large_group_gives_its_rows_of_the_named_month_first(db_session, ws):
    names = dict.fromkeys(range(2), "Office North Wing") | {2: "Office of Sports"}
    hits = await with_rows(db_session, ws, [8, 9, 10, 11], offices=names)
    question = "Office North Wing events in November"
    reading = await read(db_session, ws, question, [hits[0]], budget=500)
    wanted = [h for h in hits if "North" in h.chunk.content and "Meeting 11" in h.chunk.content]
    assert reading.context.text.count("Meeting 11-") == len(wanted) > 10
