"""SPEC D9: table rows as their own chunks (with the column names and the document title),
the OCR holiday-list fix, and reprocessing a PUBLISHED document in place."""

import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from app.models import AuditLog, Chunk, SearchTerm
from app.providers.base import EmbeddingError, EmbeddingUnavailable
from app.providers.fakes import FakeEmbedder
from app.reprocess import reprocess_published
from app.services.rag.chunking.chunking import build_embed_text, chunk_blocks
from app.services.rag.extraction.parsing import (
    Block,
    _is_ocr_heading,
    is_ocr_table_row,
    parse_pdf,
    table_lines,
)
from app.services.rag.ingestion import ingest as ingest_service
from app.services.rag.ingestion.ingest import TransientIngestError, personal_data_covered
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.doc_helpers import chunks_of, get_doc, ingest, upload
from tests.factories import make_document, make_workspace
from tests.fixture_builder import Grid, Para, build_pdf

HOLIDAY_SCAN_TEXT = """ASKDESK DEMO COLLEGE, DEMO NAGAR - DEMO STATE
CIRCULAR
LIST OF HOLIDAYS 2027
S. No OCCASION / FESTIVAL DATE DAY
1 BHOGI 14-01-2027 THURSDAY
4 REPUBLIC DAY 26-01-2027 TUESDAY
17. | DEEPAVALI 29-09-2027 | FRIDAY
Note: If there is any change in date of holiday by the State Govt., the same will be incorporated
accordingly.
"""


class TextOcr:
    def __init__(self, text: str) -> None:
        self.text = text

    def __call__(self, page) -> str:
        return self.text


# --- parsing and chunking ---------------------------------------------------------------


def test_table_lines_mark_rows_and_carry_the_column_names():
    lines = table_lines(
        [["Holiday list 2026", None, None], ["Date", "Day", "Holiday"], ["2 Oct", "Fri", "Gandhi"]]
    )
    assert [(x.text, x.is_row, x.header) for x in lines] == [
        ("Holiday list 2026", False, None),
        ("Date: 2 Oct, Day: Fri, Holiday: Gandhi", True, "Date, Day, Holiday"),
    ]


def test_each_row_also_becomes_its_own_chunk():
    blocks = [
        Block("The college is closed on these days for festivals and national holidays.", 1, "H"),
        Block("Date: 2 Oct, Day: Fri, Holiday: Gandhi Jayanti", 1, "H", False, True, "Date, Day"),
        Block("Date: 9 Nov, Day: Mon, Holiday: Diwali", 1, "H", False, True, "Date, Day"),
    ]
    chunks = chunk_blocks(blocks)
    assert len(chunks) == 3  # one normal chunk with everything + 2 row chunks
    assert not chunks[0].is_table_row and "Diwali" in chunks[0].content
    assert [c.content for c in chunks[1:]] == [blocks[1].text, blocks[2].text]
    assert all(c.is_table_row and c.table_header == "Date, Day" for c in chunks[1:])
    assert chunk_blocks(blocks, table_rows=False) == chunks[:1]


def test_a_row_is_embedded_with_title_date_section_and_columns():
    text = build_embed_text(
        "Holidays 2026",
        dt.date(2026, 1, 2),
        "List",
        "Date: 9 Nov, Holiday: Diwali",
        "Date, Holiday",
    )
    assert text.splitlines() == [
        "Holidays 2026 · 2026-01-02 · List",
        "Table columns: Date, Holiday",
        "Date: 9 Nov, Holiday: Diwali",
    ]
    assert build_embed_text("T", None, None, "x") == "T\nx"  # normal chunks unchanged


@pytest.mark.parametrize(
    ("line", "row"),
    [
        ("1 BHOGI 14-01-2027 THURSDAY", True),
        ("17. | DEEPAVALI 29-09-2027 | FRIDAY", True),
        ("3 Gandhi Jayanthi 02nd October Friday", True),
        ("Republic Day 26-01-2027 Tuesday", False),  # no serial number
        ("1. Students must reach the hall 45 minutes early.", False),  # no date
        ("12 " + "word " * 20 + "14-01-2027", False),  # too long: a sentence
    ],
)
def test_ocr_table_rows(line, row):
    assert is_ocr_table_row(line) is row


def test_a_line_with_a_date_is_never_an_ocr_heading():
    assert _is_ocr_heading("LIST OF HOLIDAYS 2027")
    assert not _is_ocr_heading("1 BHOGI 14-01-2027 THURSDAY")
    assert not _is_ocr_heading("REPUBLIC DAY 26 JANUARY")


def test_scanned_holiday_rows_are_kept_as_text_and_rows():
    """Prompt 8A: every ALL CAPS row of the scanned 2027 holiday list became a section
    title, so "Deepavali 2027" was in no chunk's text."""
    parsed = parse_pdf(build_pdf([[]]), ocr=TextOcr(HOLIDAY_SCAN_TEXT))
    rows = [b for b in parsed.blocks if b.is_table_row]
    assert [r.text for r in rows] == [
        "1 BHOGI 14-01-2027 THURSDAY",
        "4 REPUBLIC DAY 26-01-2027 TUESDAY",
        "17. | DEEPAVALI 29-09-2027 | FRIDAY",
    ]
    assert all(r.is_ocr and r.page == 1 for r in rows)
    assert rows[0].table_header == "LIST OF HOLIDAYS 2027"  # OCR: the section title
    chunks = chunk_blocks(parsed.blocks)
    assert any("DEEPAVALI 29-09-2027" in c.content and not c.is_table_row for c in chunks)


def test_pdf_tables_give_row_blocks():
    pdf = build_pdf(
        [[Para("Holidays", size=16, bold=True), Grid([["Date", "Holiday"], ["9 Nov", "Diwali"]])]]
    )
    rows = [b for b in parse_pdf(pdf).blocks if b.is_table_row]
    assert [(r.text, r.table_header) for r in rows] == [
        ("Date: 9 Nov, Holiday: Diwali", "Date, Holiday")
    ]


# --- reprocess a published document in place ---------------------------------------------


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, email_domain="college.edu")


@pytest.fixture
async def admin_client(db_client, db_session, settings, ws):
    admin = await make_active_user(db_session, ws, role="admin")
    return await log_in(db_client, db_session, settings, admin)


async def published_doc(client, session, storage, settings, ws, **kw):
    r = await upload(client, name="academic_calendar_table.pdf", **kw)
    assert r.status_code == 201, r.text
    doc_id = r.json()["id"]
    off = settings.model_copy(update={"TABLE_ROW_CHUNKS": False})  # ingested with old rules
    assert await ingest(session, storage, off, doc_id) == "draft"
    doc = await get_doc(session, doc_id)
    doc.status, doc.doc_date = "published", dt.date(2025, 7, 1)
    await session.flush()
    return doc


async def run(session, storage, settings, doc_id, embedder=None, **kw):
    return await ingest_service.reingest_published(
        session,
        document_id=doc_id,
        storage=storage,
        embedder=embedder or FakeEmbedder(),
        settings=settings,
        ocr=None,
        **kw,
    )


async def test_unchanged_pieces_keep_their_id_and_are_not_embedded_again(
    admin_client, db_session, storage, settings, ws
):
    """D107: a citation of an old answer still opens after the document is read again."""
    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    assert await run(db_session, storage, settings, doc.id) == "swapped"
    before = {c.id: c.content for c in await chunks_of(db_session, doc.id)}
    asked: list[str] = []

    class Counting(FakeEmbedder):
        async def embed(self, texts):
            asked.extend(texts)
            return await super().embed(texts)

    assert await run(db_session, storage, settings, doc.id, embedder=Counting()) == "swapped"
    assert {c.id: c.content for c in await chunks_of(db_session, doc.id)} == before
    assert len(asked) == 1  # only the check that the model is still the same


async def test_new_chunks_swap_in_and_the_document_stays_published(
    admin_client, db_session, storage, settings, ws
):
    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    before = await chunks_of(db_session, doc.id)
    assert await run(db_session, storage, settings, doc.id) == "swapped"
    after = await chunks_of(db_session, doc.id)
    saved = await get_doc(db_session, doc.id)
    assert saved.status == "published"
    assert len(after) > len(before)  # + one chunk per table row
    rows = [c for c in after if c.embed_text.splitlines()[1].startswith("Table columns:")]
    assert rows and all(c.content.startswith("Date:") for c in rows)
    assert [c.chunk_index for c in after] == list(range(len(after)))
    terms = set((await db_session.execute(select(SearchTerm.term))).scalars())
    assert "semester" in terms  # the vocabulary was refreshed (SPEC D7)


@pytest.mark.parametrize("problem", ["file", "embedding"])
async def test_a_failure_keeps_the_old_chunks(
    admin_client, db_session, storage, settings, ws, problem
):
    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    before = [c.id for c in await chunks_of(db_session, doc.id)]
    embedder = None
    if problem == "file":
        storage.delete(doc.storage_key)
    else:

        class Broken:
            async def embed(self, texts):
                raise EmbeddingError("bad input")

        embedder = Broken()
    assert await run(db_session, storage, settings, doc.id, embedder) == "failed"
    assert [c.id for c in await chunks_of(db_session, doc.id)] == before
    after = await get_doc(db_session, doc.id)
    assert after.status == "published"
    # 9C2 DO11: the admin sees that the reprocess changed nothing (page note + audit row)
    assert "old text still answers" in after.failure_reason


async def test_ollama_down_asks_for_a_retry_and_keeps_the_chunks(
    admin_client, db_session, storage, settings, ws
):
    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    before = [c.id for c in await chunks_of(db_session, doc.id)]

    class Down:
        async def embed(self, texts):
            raise EmbeddingUnavailable("connection refused")

    with pytest.raises(TransientIngestError):
        await run(db_session, storage, settings, doc.id, Down())
    assert [c.id for c in await chunks_of(db_session, doc.id)] == before


async def test_documents_that_are_not_published_are_skipped(
    admin_client, db_session, storage, settings, ws
):
    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    doc.status = "unpublished"
    await db_session.flush()
    assert await run(db_session, storage, settings, doc.id) == "skipped"
    assert await run(db_session, storage, settings, uuid.uuid4()) == "skipped"


async def test_new_personal_data_stops_the_swap(admin_client, db_session, storage, settings, ws):
    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    before = [c.id for c in await chunks_of(db_session, doc.id)]
    ws.settings = {"roll_number_pattern": r"\b(?:Sep|Oct)\b"}  # now "personal data"
    await db_session.flush()
    assert await run(db_session, storage, settings, doc.id) == "personal_data"
    assert [c.id for c in await chunks_of(db_session, doc.id)] == before
    assert "personal data" in (await get_doc(db_session, doc.id)).failure_reason  # DO11
    from sqlalchemy import select

    from app.models import AuditLog

    results = (
        await db_session.execute(
            select(AuditLog.details).where(AuditLog.action == "reprocess_published_result")
        )
    ).scalars()
    assert [d["result"] for d in results] == ["personal_data"]


@pytest.mark.parametrize(
    ("old", "new", "covered"),
    [
        (None, None, True),
        (None, {"counts": {"phone": 1}}, False),
        ({"counts": {"phone": 2}}, {"counts": {"phone": 2, "email": 0}}, True),
        ({"counts": {"phone": 2}}, {"counts": {"phone": 3}}, False),
        ({"counts": {"phone": 2}}, {"counts": {"email": 1}}, False),
    ],
)
def test_personal_data_covered(old, new, covered):
    assert personal_data_covered(old, new) is covered


async def test_admin_endpoint_audits_and_queues(
    admin_client, db_session, storage, settings, ws, ingest_queue
):
    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    r = await admin_client.post(
        f"/documents/{doc.id}/reprocess-published", headers=csrf(admin_client)
    )
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "published"
    assert ingest_queue.reprocessed == [doc.id]
    action = await db_session.scalar(select(AuditLog.action).where(AuditLog.target_id == doc.id))
    assert action == "reprocess_published"


async def test_only_published_documents_and_a_working_queue(
    admin_client, db_session, ws, ingest_queue
):
    draft = await make_document(db_session, ws, status="draft", doc_date=dt.date(2025, 1, 1))
    r = await admin_client.post(
        f"/documents/{draft.id}/reprocess-published", headers=csrf(admin_client)
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_published"
    published = await make_document(
        db_session, ws, status="published", doc_date=dt.date(2025, 1, 1)
    )
    ingest_queue.fail = True
    r = await admin_client.post(
        f"/documents/{published.id}/reprocess-published", headers=csrf(admin_client)
    )
    assert r.status_code == 503
    other = await make_document(
        db_session,
        await make_workspace(db_session),
        status="published",
        doc_date=dt.date(2025, 1, 1),
    )
    ingest_queue.fail = False
    r = await admin_client.post(
        f"/documents/{other.id}/reprocess-published", headers=csrf(admin_client)
    )
    assert r.status_code == 404


async def test_command_line_audits_and_queues_published_documents(db_session):
    ws = await make_workspace(db_session, slug="cli-test")
    day = dt.date(2025, 1, 1)
    published = await make_document(db_session, ws, status="published", doc_date=day)
    await make_document(db_session, ws, status="draft", doc_date=day)
    queued = []

    async def enqueue(doc_id):
        queued.append(doc_id)

    assert await reprocess_published(db_session, "cli-test", enqueue) == [published.id]
    assert queued == [published.id]
    entry = await db_session.scalar(select(AuditLog).where(AuditLog.target_id == published.id))
    assert entry.action == "reprocess_published" and entry.actor_user_id is None
    assert entry.details["by"] == "command line"
    assert (await get_doc(db_session, published.id)).status == "published"


async def test_row_chunks_are_found_through_search(admin_client, db_session, storage, settings, ws):
    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    await run(db_session, storage, settings, doc.id)
    rows = (
        (
            await db_session.execute(
                select(Chunk.content).where(
                    Chunk.document_id == doc.id, Chunk.content.like("Date:%")
                )
            )
        )
        .scalars()
        .all()
    )
    assert any("Mid-semester exams begin" in r for r in rows)


def test_diversify_moves_a_documents_extra_chunks_down():
    from app.services.rag.retrieval.search import SearchHit, SearchResult, diversify

    class C:
        def __init__(self, i):
            self.id = i

    class D:
        def __init__(self, i):
            self.id = i

    a, b = D("calendar"), D("circular")
    hits = [SearchHit(C(i), a, 1.0, None, None, None) for i in range(4)]
    hits.append(SearchHit(C("x"), b, 0.5, None, None, None))
    result = SearchResult(hits=hits[:3], candidates=hits, vector_count=5, keyword_count=0,
                          best_similarity=None)  # fmt: skip
    ranked = diversify(result, max_per_document=2, top_n=3)
    assert [h.chunk.id for h in ranked.candidates] == [0, 1, "x", 2, 3]  # nothing dropped
    assert [h.chunk.id for h in ranked.hits] == [0, 1, "x"]


async def test_a_row_chunk_is_answered_with_the_chunk_around_it(db_session, ws):
    """Small-to-big: "list all holidays" found two row chunks, and the 2-per-document limit
    then kept the full table out of the answer (Prompt 8A eval, dev-046)."""
    from app.services.authentication.permissions import Viewer
    from app.services.rag.retrieval.search import SearchHit, SearchResult, rows_to_parents
    from tests.search_helpers import add_chunk

    doc = await make_document(db_session, ws, status="published", doc_date=dt.date(2026, 1, 2))
    table = "Holidays:\nDate: 9 Nov, Holiday: Diwali\nDate: 25 Dec, Holiday: Christmas"
    parent = await add_chunk(db_session, doc, table, index=0)
    rows = []
    for i, line in enumerate(table.splitlines()[1:], start=1):
        row = await add_chunk(db_session, doc, line, index=i)
        row.embed_text = f"Holidays · 2026-01-02\nTable columns: Date, Holiday\n{line}"
        rows.append(row)
    draft = await make_document(db_session, ws, status="draft", doc_date=dt.date(2026, 1, 2))
    hidden_parent = await add_chunk(db_session, draft, "Secret: Date: 9 Nov, Holiday: Diwali")
    await db_session.flush()

    def hit(chunk, document):
        return SearchHit(chunk, document, 1.0, None, None, 0.6)

    result = SearchResult(
        hits=[], vector_count=2, keyword_count=0, best_similarity=0.6,
        candidates=[hit(rows[1], doc), hit(rows[0], doc)],
    )  # fmt: skip
    viewer = Viewer(workspace_id=ws.id, role="member")
    swapped = await rows_to_parents(db_session, viewer, result, depth=10, top_n=8)
    assert [h.chunk.id for h in swapped.candidates] == [parent.id]  # both rows -> one parent
    assert hidden_parent.id not in {h.chunk.id for h in swapped.candidates}
    plain = SearchResult(
        hits=[], vector_count=1, keyword_count=0, best_similarity=0.6,
        candidates=[hit(parent, doc)],
    )  # fmt: skip
    assert await rows_to_parents(db_session, viewer, plain, depth=10, top_n=8) is plain


async def test_only_the_newest_reprocess_request_swaps(
    admin_client, db_session, storage, settings, ws
):
    """9C2 DO9: two reprocess requests for one published document; the older job, still
    embedding when the second request came, must not swap its chunks in."""
    from app.services.documents.document_states import new_job_token

    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    before = [c.id for c in await chunks_of(db_session, doc.id)]

    class SecondRequestMeanwhile(FakeEmbedder):
        async def embed(self, texts):
            fresh = await get_doc(db_session, doc.id)
            new_job_token(fresh)  # what POST /documents/{id}/reprocess does
            await db_session.commit()
            return await super().embed(texts)

    assert await run(db_session, storage, settings, doc.id, SecondRequestMeanwhile()) == "skipped"
    assert [c.id for c in await chunks_of(db_session, doc.id)] == before
    assert await run(db_session, storage, settings, doc.id) == "swapped"  # the newer job


async def test_the_reprocess_endpoint_takes_a_new_job_token(
    admin_client, db_session, storage, settings, ws
):
    doc = await published_doc(admin_client, db_session, storage, settings, ws)
    old = doc.processing_token
    from tests.auth_helpers import csrf

    await db_session.commit()
    r = await admin_client.post(
        f"/documents/{doc.id}/reprocess-published", headers=csrf(admin_client)
    )
    assert r.status_code == 202, r.text
    assert (await get_doc(db_session, doc.id)).processing_token != old


# --- D80: rows know the title row of their table -----------------------------------------------

CALENDAR = [
    ["S. No.", "Details", "Date"],
    ["Odd Semester - AY 2026-27", None, None],
    ["1.", "Commencement of Classes", "03.08.2026"],
    ["2.", "Date of Result Declaration", "06.02.2027"],
    ["Even Semester - AY 2026-27", None, None],
    ["1.", "Commencement of Classes", "25.01.2027"],
    ["", "(all programmes)", ""],
    ["2.", "Date of Result Declaration", "19.06.2027"],
]


def test_rows_know_their_title_row():
    lines = table_lines(CALENDAR)
    titles = [(line.is_row, line.title) for line in lines]
    odd, even = "Odd Semester - AY 2026-27", "Even Semester - AY 2026-27"
    assert [line.text for line in lines if not line.is_row] == [odd, even]
    assert titles == [
        (False, None),
        (True, odd),
        (True, odd),
        (False, None),
        (True, even),  # D85: with the rest of its long cell, which is not a title either
        (True, even),
    ]


@pytest.mark.parametrize(
    "first_cell", ["12", "Note: see the circular.", "Holi", "03.08.2026", "x" * 120]
)
def test_other_one_cell_rows_are_not_titles(first_cell):
    rows = [["No", "Event"], [first_cell, None], ["2", "Sports day"]]
    assert all(line.title is None for line in table_lines(rows))


def test_a_title_merged_from_the_second_column_is_a_title():
    """The real calendars: ["", "Even Semester - AY 2026-27", None, None, None, ""]."""
    title = "Even Semester - AY 2026-27"
    rows = [
        ["S. No.", None, "Details", "Date", "Day", None],
        ["", title, None, None, None, ""],
        ["1.", None, "Commencement of Classes", "25.01.2027", "Monday", None],
        ["", None, "(all programmes)", "", "", None],
        ["2.", None, "Last Day of Teaching", "20.05.2027", "Thursday", None],
    ]
    lines = table_lines(rows)
    assert [line.title for line in lines if line.is_row] == [title] * 2
    assert "Details: Commencement of Classes (all programmes)" in lines[1].text  # D85
    assert [line.text for line in lines if not line.is_row] == [title]


def test_a_table_without_title_rows_has_none():
    lines = table_lines([["No", "Event"], ["1", "Sports day"], ["2", "Tech fest"]])
    assert [line.title for line in lines] == [None, None]


def test_every_chunk_and_row_of_a_long_table_names_the_title():
    title = "Even Semester - AY 2026-27"
    rows = [["S. No.", "Details", "Date"], [title, None, None]] + [
        [f"{i}.", f"Event number {i} of the semester calendar", f"{i:02d}.02.2027"]
        for i in range(1, 28)
    ]
    blocks = [Block(x.text, 1, None, False, x.is_row, x.header, x.title) for x in table_lines(rows)]
    chunks = chunk_blocks(blocks, max_tokens=120, overlap_tokens=20)
    parts = [c for c in chunks if not c.is_table_row]
    assert len(parts) > 2
    assert all(c.content.startswith(title) for c in parts)
    assert all(c.content.count(title) == 1 for c in parts)
    row = next(c for c in chunks if c.is_table_row and "Event number 20 " in c.content)
    assert title not in row.content  # the row's own text stays findable in its parent chunk
    text = build_embed_text("Calendar", None, None, row.content, row.table_header, row.table_title)
    assert text.splitlines()[0] == f"Calendar · {title}"


def test_a_table_that_goes_on_over_the_page_break_keeps_its_title():
    title = "Even Semester - AY 2026-27"
    head = ["S. No.", "Details", "Date"]
    first = Grid([head, [title, "", ""], ["1.", "Commencement of Classes", "25.01.2027"]])
    second = Grid([head, ["2.", "Date of Result Declaration", "19.06.2027"]])
    text = "This paragraph stands between the two tables and has enough words to be kept."
    joined = parse_pdf(build_pdf([[first], [second]])).blocks
    assert [b.table_title for b in joined if b.is_table_row] == [title, title]
    apart = parse_pdf(build_pdf([[first], [Para(text), second]])).blocks
    assert [b.table_title for b in apart if b.is_table_row] == [title, None]


@pytest.mark.parametrize(
    ("line", "title"),
    [
        ("Even Semester - AY 2026-27", "Even Semester - AY 2026-27"),
        ("The dates of 2027 are given below:", None),
        ("Applicable to all programmes", None),
        ("This circular of 2026 is sent to every department and every student here", None),
    ],
)
def test_a_period_line_right_above_a_table_is_its_title(line, title):
    grid = Grid([["No", "Event"], ["1.", "Classes start"], ["2.", "Results are declared"]])
    blocks = parse_pdf(build_pdf([[Para(line), grid]])).blocks
    assert {b.table_title for b in blocks if b.is_table_row} == {title}
    assert any(line in b.text for b in blocks if not b.is_table_row)  # the line itself stays
