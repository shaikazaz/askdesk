"""Ingestion (SPEC C1-C5, B7): the core service with a real test database, and the Celery
task's retry, time-limit and failure handling."""

import datetime as dt
import uuid

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import delete, func, select, text

from app.models import Chunk, Document
from app.providers.base import EmbeddingError, EmbeddingUnavailable
from app.providers.fakes import FakeEmbedder
from app.services.documents.document_states import change_status
from app.services.rag.extraction.parsing import NO_TEXT_AFTER_OCR
from app.services.rag.ingestion import ingest as ingest_service
from app.services.rag.ingestion.ingest import TransientIngestError, mark_failed
from app.tasks import ingest as ingest_task
from tests.auth_helpers import log_in, make_active_user
from tests.doc_helpers import chunks_of, get_doc, ingest, upload
from tests.factories import make_document, make_workspace
from tests.fixture_builder import Para, build_pdf

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, email_domain="college.edu")


@pytest.fixture
async def staff_client(db_client, db_session, settings, ws):
    staff = await make_active_user(db_session, ws, role="staff")
    return await log_in(db_client, db_session, settings, staff)


async def uploaded(client, **kw) -> str:
    r = await upload(client, **kw)
    assert r.status_code == 201, r.text
    return r.json()["id"]


class BrokenEmbedder:
    dim = 1024

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def embed(self, texts):
        raise self.error


# --- the core service ----------------------------------------------------------------------


async def test_pdf_becomes_a_draft_with_embedded_chunks(
    staff_client, db_session, storage, settings
):
    doc_id = await uploaded(staff_client, title="Exam Rules", doc_date="2025-07-01")
    embedder = FakeEmbedder()
    assert await ingest(db_session, storage, settings, doc_id, embedder) == "draft"

    doc = await get_doc(db_session, doc_id)
    assert (doc.status, doc.page_count, doc.failure_reason, doc.pii_findings) == (
        "draft",
        2,
        None,
        None,
    )
    chunks = await chunks_of(db_session, doc_id)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert {c.page for c in chunks} == {1, 2}
    attendance = next(c for c in chunks if "75% attendance" in c.content)
    assert attendance.section == "1. Eligibility"
    assert attendance.embed_text.startswith("Exam Rules · 2025-07-01 · 1. Eligibility\n")
    assert all(len(c.embedding) == 1024 for c in chunks)
    assert embedder.calls == [[c.embed_text for c in chunks]]  # header + content is embedded


async def test_keyword_column_is_filled(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client)
    await ingest(db_session, storage, settings, doc_id)
    hits = await db_session.scalar(
        select(func.count())
        .select_from(Chunk)
        .where(
            Chunk.document_id == uuid.UUID(doc_id),
            Chunk.tsv.op("@@")(func.websearch_to_tsquery("english", "revaluation fee")),
        )
    )
    assert hits == 1


async def test_vector_search_finds_the_right_chunk(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client)
    embedder = FakeEmbedder()
    await ingest(db_session, storage, settings, doc_id, embedder)
    query = embedder.vector("mobile phones smart watches examination hall")
    # Exact scan: this test checks cosine ordering, not the HNSW index. Rolled-back chunks of
    # earlier tests (many with this very vector) stay in the index until VACUUM and can hide
    # the live row from an index scan (see test_search_dead_rows.py).
    await db_session.execute(text("SET LOCAL enable_indexscan = off"))
    best = await db_session.scalar(
        select(Chunk.content)
        .where(Chunk.document_id == uuid.UUID(doc_id))
        .order_by(Chunk.embedding.cosine_distance(query))
        .limit(1)
    )
    assert "Mobile phones" in best


async def test_docx_chunks_keep_sections(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client, name="library_handbook.docx", mime=DOCX_MIME)
    assert await ingest(db_session, storage, settings, doc_id) == "draft"
    chunks = await chunks_of(db_session, doc_id)
    assert all(c.page is None for c in chunks)
    table = next(c for c in chunks if "Member: Faculty, Books: 10, Days: 90" in c.content)
    assert table.section == "Loan limits"
    assert table.embed_text.startswith("library handbook · Loan limits\n")  # no date yet


async def test_running_twice_changes_nothing(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client)
    await ingest(db_session, storage, settings, doc_id)
    first = [(c.id, c.content) for c in await chunks_of(db_session, doc_id)]
    assert await ingest(db_session, storage, settings, doc_id) == "skipped"  # already a draft
    assert [(c.id, c.content) for c in await chunks_of(db_session, doc_id)] == first


async def test_a_rerun_replaces_old_chunks_instead_of_adding(
    staff_client, db_session, storage, settings
):
    doc_id = await uploaded(staff_client)
    await ingest(db_session, storage, settings, doc_id)
    contents = [c.content for c in await chunks_of(db_session, doc_id)]
    doc = await get_doc(db_session, doc_id)
    doc.status = "processing"  # as after "Reprocess"
    await db_session.commit()
    assert await ingest(db_session, storage, settings, doc_id) == "draft"
    assert [c.content for c in await chunks_of(db_session, doc_id)] == contents


async def test_leftover_chunks_from_a_crashed_run_are_replaced(
    staff_client, db_session, storage, settings
):
    doc_id = await uploaded(staff_client)
    db_session.add(
        Chunk(
            workspace_id=(await get_doc(db_session, doc_id)).workspace_id,
            document_id=uuid.UUID(doc_id),
            chunk_index=99,
            content="stale",
            embed_text="stale",
            token_count=1,
        )
    )
    await db_session.commit()
    await ingest(db_session, storage, settings, doc_id)
    assert "stale" not in [c.content for c in await chunks_of(db_session, doc_id)]


async def test_scanned_pdf_fails_with_a_reason(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client, name="scan.pdf", data=build_pdf([[], []]))
    assert await ingest(db_session, storage, settings, doc_id) == "failed"
    doc = await get_doc(db_session, doc_id)
    assert (doc.status, doc.failure_reason) == ("failed", NO_TEXT_AFTER_OCR)  # OCR found nothing
    assert await chunks_of(db_session, doc_id) == []


async def test_missing_file_fails_with_a_reason(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client)
    storage.delete((await get_doc(db_session, doc_id)).storage_key)
    assert await ingest(db_session, storage, settings, doc_id) == "failed"
    assert (await get_doc(db_session, doc_id)).failure_reason == ingest_service.FILE_MISSING_REASON


async def test_personal_data_is_recorded_masked(staff_client, db_session, storage, settings, ws):
    ws.settings = {"roll_number_pattern": r"AP\d{11}"}
    await db_session.commit()
    pdf = build_pdf(
        [
            [
                Para("The hostel warden list for the new semester is below. Call in an emergency."),
                Para("Contact Ravi on 98765 43210 or ravi@college.edu. Roll AP21110010001."),
            ]
        ]
    )
    doc_id = await uploaded(staff_client, name="list.pdf", data=pdf)
    await ingest(db_session, storage, settings, doc_id)
    doc = await get_doc(db_session, doc_id)
    assert doc.status == "draft"
    assert doc.pii_findings["counts"] == {"phone": 1, "email": 1, "roll_number": 1}
    assert {s["masked"] for s in doc.pii_findings["samples"]} == {
        "98******10",
        "r***@college.edu",
        "AP*********01",
    }


async def test_embedding_service_down_asks_for_a_retry(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client)
    broken = BrokenEmbedder(EmbeddingUnavailable("refused"))
    with pytest.raises(TransientIngestError):
        await ingest(db_session, storage, settings, doc_id, broken)
    assert (await get_doc(db_session, doc_id)).status == "processing"  # untouched, retry later


async def test_permanent_embedding_error_fails(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client)
    broken = BrokenEmbedder(EmbeddingError("model not found"))
    assert await ingest(db_session, storage, settings, doc_id, broken) == "failed"
    reason = (await get_doc(db_session, doc_id)).failure_reason
    assert reason == "Embedding failed: model not found"


async def test_document_deleted_during_embedding_is_skipped(
    staff_client, db_session, storage, settings
):
    doc_id = await uploaded(staff_client)

    class DeletingEmbedder(FakeEmbedder):
        async def embed(self, texts):
            await db_session.execute(delete(Document).where(Document.id == uuid.UUID(doc_id)))
            await db_session.commit()
            return await super().embed(texts)

    assert await ingest(db_session, storage, settings, doc_id, DeletingEmbedder()) == "skipped"
    assert await chunks_of(db_session, doc_id) == []


@pytest.mark.parametrize("status", ["draft", "failed", "published"])
async def test_only_processing_documents_are_ingested(db_session, storage, settings, ws, status):
    doc = await make_document(db_session, ws, status=status, doc_date=dt.date(2025, 1, 1))
    assert await ingest(db_session, storage, settings, doc.id) == "skipped"
    assert await ingest(db_session, storage, settings, uuid.uuid4()) == "skipped"


async def test_mark_failed_only_touches_processing_documents(db_session, ws):
    processing = await make_document(db_session, ws)
    draft = await make_document(db_session, ws, status="draft")
    assert await mark_failed(db_session, processing.id, "boom") is True
    assert await mark_failed(db_session, draft.id, "boom") is False
    assert (await get_doc(db_session, processing.id)).failure_reason == "boom"
    assert (await get_doc(db_session, draft.id)).status == "draft"


async def test_chunks_endpoint_shows_the_draft(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client, title="Exam Rules", doc_date="2025-07-01")
    await ingest(db_session, storage, settings, doc_id)
    r = await staff_client.get(f"/documents/{doc_id}/chunks")
    assert r.status_code == 200
    chunks = r.json()
    assert chunks[0]["chunk_index"] == 0 and chunks[0]["has_embedding"] is True
    assert "embedding" not in chunks[0]
    detail = (await staff_client.get(f"/documents/{doc_id}")).json()
    assert detail["status"] == "draft" and detail["chunk_count"] == len(chunks)


async def test_hnsw_and_gin_indexes_exist(db_session):
    rows = await db_session.execute(
        text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'chunks'")
    )
    defs = dict(rows.all())
    assert "USING hnsw" in defs["ix_chunks_embedding_hnsw"]
    assert "USING gin" in defs["ix_chunks_tsv_gin"]


# --- the Celery task -----------------------------------------------------------------------


async def _no_token(document_id):
    return None


@pytest.fixture
def task_calls(monkeypatch):
    """Replace the task's database work with recorders (the wrapper logic is what's tested)."""
    calls = {"ingest": 0, "failed": []}
    outcomes: list = []

    async def fake_run(document_id, job_token=None):
        calls["ingest"] += 1
        result = outcomes.pop(0) if outcomes else "draft"
        if isinstance(result, BaseException):
            raise result
        return result

    async def fake_fail(document_id, reason, job_token=None):
        calls["failed"].append(reason)
        return True

    monkeypatch.setattr(ingest_task, "run_ingest", fake_run)
    monkeypatch.setattr(ingest_task, "run_mark_failed", fake_fail)
    monkeypatch.setattr(ingest_task, "run_read_token", _no_token)
    monkeypatch.setattr(ingest_task, "backoff_seconds", lambda retries: 0)
    calls["outcomes"] = outcomes
    return calls


DOC_ID = str(uuid.uuid4())


def test_task_is_registered_with_time_limits_and_retries():
    task = ingest_task.ingest_document_task
    assert task.name == "documents.ingest"
    assert "documents.ingest" in ingest_task.celery_app.tasks
    assert (task.soft_time_limit, task.time_limit, task.max_retries) == (300, 330, 3)


def test_task_success(task_calls):
    assert ingest_task.ingest_document_task.apply(args=(DOC_ID,)).get() == "draft"
    assert task_calls["failed"] == []


def test_task_retries_then_fails_with_a_reason(task_calls):
    task_calls["outcomes"].extend([TransientIngestError("down")] * 10)
    ingest_task.ingest_document_task.apply(args=(DOC_ID,))
    assert task_calls["ingest"] == 4  # the first try + 3 retries
    assert task_calls["failed"] == [ingest_service.unavailable_reason(4)]


def test_task_recovers_when_ollama_comes_back(task_calls):
    task_calls["outcomes"].extend([TransientIngestError("down"), "draft"])
    ingest_task.ingest_document_task.apply(args=(DOC_ID,))
    assert task_calls["ingest"] == 2
    assert task_calls["failed"] == []


def test_soft_time_limit_marks_failed(task_calls):
    task_calls["outcomes"].append(SoftTimeLimitExceeded())
    assert ingest_task.ingest_document_task.apply(args=(DOC_ID,)).get() == "failed"
    assert task_calls["failed"] == [ingest_service.TIMEOUT_REASON]
    assert "5 minutes" in ingest_service.TIMEOUT_REASON


def test_unexpected_error_marks_failed_without_retrying(task_calls):
    task_calls["outcomes"].append(RuntimeError("bug"))
    assert ingest_task.ingest_document_task.apply(args=(DOC_ID,)).get() == "failed"
    assert task_calls["ingest"] == 1
    assert task_calls["failed"] == [ingest_service.INTERNAL_REASON]


def test_a_job_that_keeps_crashing_the_worker_is_failed_on_its_third_start(task_calls, redis):
    # 9C Q7: acks_late re-queues the job when the worker dies (out of memory); the same
    # message (same task id) starting a third time means it crashed the worker twice.
    task_id = str(uuid.uuid4())
    for _ in range(2):  # the first start + one re-queue after a crash
        assert ingest_task.ingest_document_task.apply(args=(DOC_ID,), task_id=task_id).get()
    assert task_calls["failed"] == []
    third = ingest_task.ingest_document_task.apply(args=(DOC_ID,), task_id=task_id).get()
    assert third == "failed"
    assert task_calls["failed"] == [ingest_service.CRASHED_REASON]
    assert task_calls["ingest"] == 2  # the file was not parsed a third time
    # Reprocess sends a NEW task: it starts fresh.
    assert ingest_task.ingest_document_task.apply(args=(DOC_ID,)).get() == "draft"


def test_backoff_grows_and_is_capped():
    waits = [ingest_task.backoff_seconds(n) for n in range(8)]
    assert 10 <= waits[0] <= 15 and 20 <= waits[1] <= 25 and 40 <= waits[2] <= 45
    assert all(w <= 305 for w in waits)


# --- C6: scanned pages and tables, end to end ----------------------------------------------


async def test_scanned_pdf_becomes_a_draft_with_ocr_chunks(
    staff_client, db_session, storage, settings
):
    doc_id = await uploaded(staff_client, name="holiday_list_scan.pdf", doc_date="2025-01-01")
    assert await ingest(db_session, storage, settings, doc_id) == "draft"  # real Tesseract
    chunks = await chunks_of(db_session, doc_id)
    assert chunks and all(c.is_ocr for c in chunks)
    assert "Gandhi Jayanti" in " ".join(c.content for c in chunks)
    shown = (await staff_client.get(f"/documents/{doc_id}/chunks")).json()
    assert all(c["is_ocr"] is True for c in shown)


async def test_ocr_turned_off_keeps_the_old_failure(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client, name="holiday_list_scan.pdf")
    outcome = await ingest_service.ingest_document(
        db_session,
        document_id=uuid.UUID(doc_id),
        storage=storage,
        embedder=FakeEmbedder(),
        settings=settings,
        ocr=None,
    )
    assert outcome == "failed"
    assert "OCR is not available" in (await get_doc(db_session, doc_id)).failure_reason


async def test_text_pdf_chunks_are_not_marked_ocr(staff_client, db_session, storage, settings):
    doc_id = await uploaded(staff_client)
    await ingest(db_session, storage, settings, doc_id)
    assert not any(c.is_ocr for c in await chunks_of(db_session, doc_id))


async def test_calendar_table_rows_are_found_by_keyword_search(
    staff_client, db_session, storage, settings
):
    doc_id = await uploaded(staff_client, name="academic_calendar_table.pdf")
    await ingest(db_session, storage, settings, doc_id)
    rows = await db_session.execute(
        select(Chunk.content).where(
            Chunk.document_id == uuid.UUID(doc_id),
            Chunk.tsv.op("@@")(func.websearch_to_tsquery("english", "mid-semester exams")),
        )
    )
    found = list(rows.scalars())
    row = "Date: 22 Sep 2025, Day: Monday, Event: Mid-semester exams begin"
    # SPEC D9: inside the page's normal chunk, and as its own row chunk
    assert len(found) == 2 and all(row in text for text in found)
    assert row in found


async def test_document_that_is_only_a_logo_fails_with_a_clear_reason(
    staff_client, db_session, storage, settings
):
    class LogoOcr:
        def __call__(self, page) -> str:
            return 'ADC\na" DEMO COLLEGE\nDemo Nagar\n'

    doc_id = await uploaded(staff_client, name="logo.pdf", data=build_pdf([[]]))
    outcome = await ingest_service.ingest_document(
        db_session,
        document_id=uuid.UUID(doc_id),
        storage=storage,
        embedder=FakeEmbedder(),
        settings=settings,
        ocr=LogoOcr(),
    )
    assert outcome == "failed"
    assert (await get_doc(db_session, doc_id)).failure_reason == ingest_service.TOO_LITTLE_TEXT


async def test_personal_data_in_a_heading_is_found(staff_client, db_session, storage, settings):
    # 9C2 DO5: section headings were skipped by the B7 scan, but they are in the chunks
    pdf = build_pdf(
        [
            [
                Para("Warden: 98765 43210", size=16, bold=True),
                Para(
                    "The hostel gate closes at 9 p.m. every day of the week, also on public "
                    "holidays, and late entry needs the written permission of the warden."
                ),
            ]
        ]
    )
    doc_id = await uploaded(staff_client, name="hostel.pdf", data=pdf)
    await ingest(db_session, storage, settings, doc_id)
    assert (await get_doc(db_session, doc_id)).pii_findings["counts"]["phone"] == 1


async def test_a_rerun_with_new_personal_data_needs_a_new_confirmation(
    staff_client, db_session, storage, settings
):
    # 9C2 DO6: the old confirmation covered 1 phone number; the re-run finds 2
    pdf = build_pdf(
        [[Para("Call 98765 43210 or 91234 56789 for the hostel office, every working day.")]]
    )
    doc_id = await uploaded(staff_client, name="office.pdf", data=pdf)
    doc = await get_doc(db_session, doc_id)
    doc.pii_findings = {"counts": {"phone": 1, "email": 0, "roll_number": 0}, "samples": []}
    doc.pii_confirmed_at = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    await db_session.commit()
    await ingest(db_session, storage, settings, doc_id)
    doc = await get_doc(db_session, doc_id)
    assert doc.pii_findings["counts"]["phone"] == 2
    assert doc.pii_confirmed_at is None  # must be confirmed again before publishing


async def test_a_document_stuck_in_processing_is_requeued_once_then_failed(db_session, ws, redis):
    # 9C2 QA8: a lost job (worker restart, Redis restart) left it "processing" for ever
    from app.core.security import utcnow
    from app.services.rag.ingestion.ingest_queue import RecordingIngestQueue

    now = utcnow()
    stuck = await make_document(db_session, ws, status="processing")
    stuck.updated_at = now - dt.timedelta(minutes=31)
    fresh = await make_document(db_session, ws, status="processing")
    await db_session.flush()
    queue = RecordingIngestQueue()
    first = await ingest_service.sweep_stuck(db_session, queue, redis, now)
    assert first == {"requeued": 1, "failed": 0}
    assert queue.queued == [stuck.id] and fresh.status == "processing"
    later = now + dt.timedelta(minutes=31)
    second = await ingest_service.sweep_stuck(db_session, queue, redis, later)
    assert second == {"requeued": 1, "failed": 1}  # `fresh` is now stuck too: its first try
    assert (await get_doc(db_session, stuck.id)).failure_reason == ingest_service.STUCK_REASON


def test_the_sweep_runs_every_15_minutes():
    from app.worker import celery_app

    assert celery_app.conf.beat_schedule["stuck-documents"]["task"] == "documents.sweep_stuck"


# --- 9C2 DO9: a job only writes if it is still the newest job for the document -------------


async def test_an_older_job_does_not_overwrite_a_newer_run(
    staff_client, db_session, storage, settings
):
    """A staff member changes the title and re-runs while an older job is still embedding.
    The older job (same file, same storage key) must not write its chunks with the old title
    or mark the document ready: only the newest job may finish it."""
    doc_id = await uploaded(staff_client, title="Old title", doc_date="2025-07-01")

    class RerunDuringEmbedding(FakeEmbedder):
        async def embed(self, texts):
            doc = await db_session.get(Document, uuid.UUID(doc_id), populate_existing=True)
            doc.status = "draft"  # the run before finished ...
            await db_session.commit()
            doc.title = "New title"  # ... then staff renamed it and pressed "Reprocess"
            change_status(doc, "processing")
            await db_session.commit()
            return await super().embed(texts)

    assert await ingest(db_session, storage, settings, doc_id, RerunDuringEmbedding()) == "skipped"
    doc = await get_doc(db_session, doc_id)
    assert doc.status == "processing"  # left for the newer job
    assert await chunks_of(db_session, doc_id) == []
    # the newer job then finishes it with the new title
    assert await ingest(db_session, storage, settings, doc_id) == "draft"
    assert all(c.embed_text.startswith("New title") for c in await chunks_of(db_session, doc_id))


async def test_an_older_job_cannot_fail_a_newer_run(db_session, ws):
    doc = await make_document(db_session, ws)
    old_token = doc.processing_token
    doc.status = "draft"
    change_status(doc, "processing")  # a re-run: new token
    await db_session.commit()
    assert doc.processing_token != old_token
    assert await mark_failed(db_session, doc.id, "old job crashed", token=old_token) is False
    assert (await get_doc(db_session, doc.id)).status == "processing"
    assert await mark_failed(db_session, doc.id, "boom", token=doc.processing_token) is True


def test_the_task_reads_the_job_token_before_it_starts(monkeypatch):
    """The Celery task's crash/timeout paths fail the document only for the job that
    crashed: the token is read when the job starts and handed to every step."""
    token = uuid.uuid4()
    seen = {}

    async def read_token(doc_id):
        return token

    async def boom(doc_id, job_token):
        seen["ingest"] = job_token
        raise SoftTimeLimitExceeded()

    async def fake_mark_failed(doc_id, reason, job_token=None):
        seen["failed"] = job_token
        return True

    monkeypatch.setattr(ingest_task, "run_read_token", read_token)
    monkeypatch.setattr(ingest_task, "run_ingest", boom)
    monkeypatch.setattr(ingest_task, "run_mark_failed", fake_mark_failed)
    monkeypatch.setattr(ingest_task, "too_many_deliveries", lambda *a: False)
    assert ingest_task.ingest_document_task.apply(args=(DOC_ID,)).get() == "failed"
    assert seen == {"ingest": token, "failed": token}


async def test_read_job_token(db_session, ws):
    doc = await make_document(db_session, ws)
    assert await ingest_service.read_job_token(db_session, doc.id) == doc.processing_token
    assert await ingest_service.read_job_token(db_session, uuid.uuid4()) is None


async def test_a_sweep_requeue_takes_the_job_away_from_the_lost_job(db_session, ws, redis):
    """QA8 + DO9: when the sweep queues a stuck document again, a slow old job that is
    still alive somewhere can no longer write it."""
    from app.core.security import utcnow
    from app.services.rag.ingestion.ingest_queue import RecordingIngestQueue

    doc = await make_document(db_session, ws)
    old = doc.processing_token
    doc.updated_at = utcnow() - dt.timedelta(hours=1)
    await db_session.flush()
    counts = await ingest_service.sweep_stuck(db_session, RecordingIngestQueue(), redis, utcnow())
    assert counts["requeued"] == 1
    assert (await get_doc(db_session, doc.id)).processing_token not in (None, old)
    assert await mark_failed(db_session, doc.id, "old job", token=old) is False


async def test_a_synthetic_mark_in_the_footer_of_a_long_pdf_is_still_seen(
    app, staff_client, db_session, storage, settings
):
    # 9G G-E5: on 3+ pages the "SYNTHETIC TEST DOCUMENT" footer is a repeated line, and
    # repeated lines (letterheads, footers) were removed before the guard looked for the mark.
    from app.services.demo_only import SYNTHETIC_MARK, is_synthetic_test
    from tests.auth_helpers import csrf

    footer = Para(f"{SYNTHETIC_MARK}: made for testing, not a real circular")
    pages = [
        [
            Para(f"Hostel rules part {n} for all students of the college."),
            Para(f"Rule {n}: the hostel gate closes at ten in the night on working days."),
            Para("Visitors must sign the register at the front desk before entering."),
            footer,
        ]
        for n in range(1, 4)
    ]
    doc_id = await uploaded(
        staff_client, name="synthetic-3-pages.pdf", data=build_pdf(pages), doc_date="2026-12-01"
    )
    assert await ingest(db_session, storage, settings, doc_id) == "draft"
    assert await is_synthetic_test(db_session, uuid.UUID(doc_id))
    app.state.settings = app.state.settings.model_copy(update={"ENV": "production"})
    r = await staff_client.post(f"/documents/{doc_id}/publish", headers=csrf(staff_client))
    assert r.status_code == 409 and r.json()["error"]["code"] == "synthetic_test_document"


async def test_an_ordinary_repeated_footer_is_still_removed(
    staff_client, db_session, storage, settings
):
    pages = [
        [
            Para(f"Library rules part {n} for all students of the college."),
            Para(f"Rule {n}: books are returned within fourteen days of the issue date."),
            Para("Late returns pay a fine of two rupees per book per day."),
            Para("Registrar, AskDesk Demo College"),
        ]
        for n in range(1, 4)
    ]
    doc_id = await uploaded(
        staff_client, name="library-3-pages.pdf", data=build_pdf(pages), doc_date="2026-12-01"
    )
    await ingest(db_session, storage, settings, doc_id)
    text = " ".join(c.content for c in await chunks_of(db_session, doc_id))
    assert "fourteen days" in text and "Registrar, AskDesk Demo College" not in text
