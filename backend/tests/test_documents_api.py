"""Documents API: upload with every B1 check, list, detail, edit (B3, B4), versions,
reprocess and the personal-data confirmation (B7)."""

import datetime as dt
import uuid

import pytest

from app.api.documents import QUEUE_DOWN_REASON
from app.services.rag.ingestion.ingest_queue import RecordingIngestQueue
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.doc_helpers import fixture_bytes, get_doc, upload
from tests.factories import make_document, make_workspace
from tests.fixture_builder import Para, build_pdf

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, email_domain="college.edu")


@pytest.fixture
async def staff(db_session, ws):
    return await make_active_user(db_session, ws, role="staff")


@pytest.fixture
async def staff_client(db_client, db_session, settings, staff):
    return await log_in(db_client, db_session, settings, staff)


def stored_files(storage) -> list:
    return [p for p in storage.root.rglob("*") if p.is_file()] if storage.root.exists() else []


# --- upload (B1) ---------------------------------------------------------------------------


async def test_staff_upload_creates_a_processing_document_and_queues_it(
    staff_client, db_session, storage, ingest_queue, staff
):
    r = await upload(staff_client)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "processing"
    assert (body["version"], body["page_count"], body["visibility"]) == (1, 2, "everyone")
    assert body["title"] == "exam rules v1"  # from the file name
    assert body["original_filename"] == "exam_rules_v1.pdf"
    assert body["mime_type"] == "application/pdf"
    assert "storage_key" not in body and "sha256" not in body
    assert ingest_queue.queued == [uuid.UUID(body["id"])]

    doc = await get_doc(db_session, body["id"])
    assert doc.uploaded_by == staff.id
    assert doc.storage_key != "exam_rules_v1.pdf" and len(doc.storage_key) == 32
    assert storage.read(doc.storage_key) == fixture_bytes("exam_rules_v1.pdf")


async def test_upload_form_fields_are_saved(staff_client):
    r = await upload(
        staff_client, title="Exam Rules 2025", visibility="staff", doc_date="2025-07-01"
    )
    body = r.json()
    assert (body["title"], body["visibility"], body["doc_date"]) == (
        "Exam Rules 2025",
        "staff",
        "2025-07-01",
    )


async def test_docx_upload(staff_client):
    r = await upload(staff_client, name="library_handbook.docx", mime=DOCX_MIME)
    assert r.status_code == 201
    assert r.json()["mime_type"] == DOCX_MIME


async def test_duplicate_file_is_refused_with_409(staff_client, storage, ingest_queue):
    first = await upload(staff_client, title="Exam Rules")
    assert first.status_code == 201
    again = await upload(
        staff_client, name="copy_of_rules.pdf", data=fixture_bytes("exam_rules_v1.pdf")
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "duplicate_file"
    assert "Exam Rules" in again.json()["error"]["message"]
    assert len(stored_files(storage)) == 1
    assert len(ingest_queue.queued) == 1


async def test_same_file_in_another_workspace_is_not_a_duplicate(
    staff_client, db_session, settings, make_client
):
    assert (await upload(staff_client)).status_code == 201
    other_ws = await make_workspace(db_session)
    other = await log_in(
        make_client(),
        db_session,
        settings,
        await make_active_user(db_session, other_ws, role="staff"),
    )
    assert (await upload(other)).status_code == 201


@pytest.mark.parametrize(
    ("data", "name", "status", "code"),
    [
        (b"MZ\x90\x00 a windows program", "rules.pdf", 415, "unsupported_file_type"),
        (b"", "rules.pdf", 422, "empty_file"),
        (b"%PDF-1.4 not really", "rules.pdf", 422, "unreadable_file"),
        (None, "rules.docx", 415, "file_type_mismatch"),
    ],
)
async def test_bad_files_are_refused_and_nothing_is_stored(
    staff_client, storage, ingest_queue, data, name, status, code
):
    content = data if data is not None else fixture_bytes("exam_rules_v1.pdf")
    r = await upload(staff_client, name=name, data=content)
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code
    assert stored_files(storage) == []
    assert ingest_queue.queued == []


async def test_file_over_20_mb_is_413(staff_client, storage):
    big = b"%PDF-1.4\n" + b"0" * (20 * 1024 * 1024)
    r = await upload(staff_client, name="big.pdf", data=big)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "file_too_large"
    assert stored_files(storage) == []


async def test_more_than_300_pages_is_refused(staff_client):
    pdf = build_pdf([[Para(f"Page {i}")] for i in range(301)])
    r = await upload(staff_client, name="long.pdf", data=pdf)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "too_many_pages"


@pytest.mark.parametrize(
    "form", [{"visibility": "public"}, {"doc_date": "01/07/2025"}, {"title": "x" * 301}]
)
async def test_bad_form_fields_are_422(staff_client, storage, form):
    r = await upload(staff_client, **form)
    assert r.status_code == 422
    assert stored_files(storage) == []


async def test_upload_needs_a_file(staff_client):
    r = await staff_client.post("/documents", data={"title": "x"}, headers=csrf(staff_client))
    assert r.status_code == 422


async def test_queue_down_marks_the_document_failed_with_a_reason(app, staff_client, db_session):
    app.state.ingest_queue = RecordingIngestQueue(fail=True)
    r = await upload(staff_client)
    assert r.status_code == 201
    assert r.json()["status"] == "failed"
    assert r.json()["failure_reason"] == QUEUE_DOWN_REASON


# --- list and detail -----------------------------------------------------------------------


async def test_list_shows_only_this_workspace_newest_first(staff_client, db_session, ws):
    other_ws = await make_workspace(db_session)
    await make_document(db_session, other_ws, title="Other college secret")
    # now() is fixed inside the test's transaction, so give the older row an older time.
    old = await make_document(
        db_session,
        ws,
        title="Older",
        status="draft",
        created_at=dt.datetime(2025, 1, 1, tzinfo=dt.UTC),
    )
    await upload(staff_client, title="Newer")
    r = await staff_client.get("/documents")
    assert r.status_code == 200
    titles = [d["title"] for d in r.json()]
    assert titles == ["Newer", "Older"]

    drafts = await staff_client.get("/documents", params={"status": "draft"})
    assert [d["id"] for d in drafts.json()] == [str(old.id)]


async def test_list_rejects_an_unknown_status(staff_client):
    assert (await staff_client.get("/documents", params={"status": "deleted"})).status_code == 422


async def test_detail_includes_chunk_count(staff_client, db_session, ws):
    doc = await make_document(db_session, ws)
    r = await staff_client.get(f"/documents/{doc.id}")
    assert r.status_code == 200
    assert r.json()["chunk_count"] == 0


async def test_other_workspace_documents_are_404_everywhere(staff_client, db_session):
    other = await make_document(db_session, await make_workspace(db_session), status="draft")
    h = csrf(staff_client)
    for method, path in [
        ("GET", f"/documents/{other.id}"),
        ("GET", f"/documents/{other.id}/chunks"),
        ("PATCH", f"/documents/{other.id}"),
        ("POST", f"/documents/{other.id}/publish"),
        ("POST", f"/documents/{other.id}/unpublish"),
        ("POST", f"/documents/{other.id}/reprocess"),
        ("POST", f"/documents/{other.id}/confirm-personal-data"),
        ("DELETE", f"/documents/{other.id}"),
    ]:
        r = await staff_client.request(
            method, path, json={} if method == "PATCH" else None, headers=h
        )
        assert r.status_code == 404, (method, path)
    r = await upload(staff_client, path=f"/documents/{other.id}/versions")
    assert r.status_code == 404
    assert (await get_doc(db_session, other.id)).status == "draft"  # untouched


async def test_unknown_id_is_404(staff_client):
    assert (await staff_client.get(f"/documents/{uuid.uuid4()}")).status_code == 404


# --- edit (B3, B4) -------------------------------------------------------------------------


async def test_visibility_can_change_on_a_published_document(staff_client, db_session, ws):
    doc = await make_document(db_session, ws, status="published", doc_date=dt.date(2025, 7, 1))
    r = await staff_client.patch(
        f"/documents/{doc.id}", json={"visibility": "staff"}, headers=csrf(staff_client)
    )
    assert r.status_code == 200
    assert (r.json()["visibility"], r.json()["status"]) == ("staff", "published")


@pytest.mark.parametrize("field", [{"title": "New"}, {"doc_date": "2026-01-01"}])
async def test_title_and_date_of_a_published_document_cannot_change(
    staff_client, db_session, ws, field
):
    doc = await make_document(db_session, ws, status="published", doc_date=dt.date(2025, 7, 1))
    r = await staff_client.patch(f"/documents/{doc.id}", json=field, headers=csrf(staff_client))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "not_editable"


async def test_changing_a_drafts_date_processes_it_again(
    staff_client, db_session, ws, ingest_queue
):
    doc = await make_document(db_session, ws, status="draft")
    r = await staff_client.patch(
        f"/documents/{doc.id}", json={"doc_date": "2025-07-01"}, headers=csrf(staff_client)
    )
    assert r.status_code == 200
    assert (r.json()["doc_date"], r.json()["status"]) == ("2025-07-01", "processing")
    assert ingest_queue.queued == [doc.id]


async def test_same_values_do_not_reprocess(staff_client, db_session, ws, ingest_queue):
    doc = await make_document(db_session, ws, status="draft", title="Same")
    r = await staff_client.patch(
        f"/documents/{doc.id}",
        json={"title": "Same", "visibility": "staff"},
        headers=csrf(staff_client),
    )
    assert r.json()["status"] == "draft"
    assert ingest_queue.queued == []


async def test_failed_document_date_changes_without_requeue(
    staff_client, db_session, ws, ingest_queue
):
    doc = await make_document(db_session, ws, status="failed")
    r = await staff_client.patch(
        f"/documents/{doc.id}", json={"doc_date": "2025-07-01"}, headers=csrf(staff_client)
    )
    assert (r.json()["status"], r.json()["doc_date"]) == ("failed", "2025-07-01")
    assert ingest_queue.queued == []


async def test_processing_document_title_is_409(staff_client, db_session, ws):
    doc = await make_document(db_session, ws, status="processing")
    r = await staff_client.patch(
        f"/documents/{doc.id}", json={"title": "x"}, headers=csrf(staff_client)
    )
    assert r.status_code == 409


@pytest.mark.parametrize(
    "body", [{"title": None}, {"visibility": None}, {"title": ""}, {"visibility": "public"}]
)
async def test_bad_patch_bodies_are_422(staff_client, db_session, ws, body):
    doc = await make_document(db_session, ws, status="draft")
    r = await staff_client.patch(f"/documents/{doc.id}", json=body, headers=csrf(staff_client))
    assert r.status_code == 422


# --- reprocess -----------------------------------------------------------------------------


async def test_reprocess_a_failed_document(staff_client, db_session, ws, ingest_queue):
    doc = await make_document(db_session, ws, status="failed", failure_reason="Ollama down")
    r = await staff_client.post(f"/documents/{doc.id}/reprocess", headers=csrf(staff_client))
    assert r.status_code == 202
    assert (r.json()["status"], r.json()["failure_reason"]) == ("processing", None)
    assert ingest_queue.queued == [doc.id]


async def test_reprocess_a_stuck_processing_document_just_requeues(
    staff_client, db_session, ws, ingest_queue
):
    doc = await make_document(db_session, ws, status="processing")
    r = await staff_client.post(f"/documents/{doc.id}/reprocess", headers=csrf(staff_client))
    assert r.status_code == 202
    assert ingest_queue.queued == [doc.id]


@pytest.mark.parametrize("status", ["published", "replaced", "unpublished"])
async def test_reprocess_of_a_live_or_old_document_is_409(
    staff_client, db_session, ws, ingest_queue, status
):
    doc = await make_document(db_session, ws, status=status, doc_date=dt.date(2025, 1, 1))
    r = await staff_client.post(f"/documents/{doc.id}/reprocess", headers=csrf(staff_client))
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "invalid_status_change"
    assert ingest_queue.queued == []


# --- personal data confirmation (B7) -------------------------------------------------------

PII = {"counts": {"phone": 1, "email": 0, "roll_number": 0}, "samples": []}


async def test_staff_confirm_personal_data(staff_client, db_session, ws, staff):
    doc = await make_document(db_session, ws, status="draft", pii_findings=PII)
    r = await staff_client.post(
        f"/documents/{doc.id}/confirm-personal-data", headers=csrf(staff_client)
    )
    assert r.status_code == 200
    assert r.json()["personal_data_confirmed_at"] is not None
    assert (await get_doc(db_session, doc.id)).pii_confirmed_by == staff.id


async def test_nothing_to_confirm_is_409(staff_client, db_session, ws):
    doc = await make_document(db_session, ws, status="draft")
    r = await staff_client.post(
        f"/documents/{doc.id}/confirm-personal-data", headers=csrf(staff_client)
    )
    assert (r.status_code, r.json()["error"]["code"]) == (409, "no_personal_data")


async def test_only_drafts_can_be_confirmed(staff_client, db_session, ws):
    doc = await make_document(db_session, ws, status="processing", pii_findings=PII)
    r = await staff_client.post(
        f"/documents/{doc.id}/confirm-personal-data", headers=csrf(staff_client)
    )
    assert (r.status_code, r.json()["error"]["code"]) == (409, "not_a_draft")


# --- new versions (B5, upload side) --------------------------------------------------------


async def test_new_version_joins_the_same_group(staff_client, db_session, ws, ingest_queue):
    v1 = await make_document(
        db_session,
        ws,
        title="Exam Rules",
        visibility="staff",
        status="published",
        doc_date=dt.date(2025, 7, 1),
    )
    r = await upload(
        staff_client,
        name="exam_rules_v2.pdf",
        path=f"/documents/{v1.id}/versions",
        doc_date="2025-12-01",
    )
    assert r.status_code == 201, r.text
    v2 = r.json()
    assert v2["version_group_id"] == str(v1.version_group_id)
    assert (v2["version"], v2["status"], v2["doc_date"]) == (2, "processing", "2025-12-01")
    assert (v2["title"], v2["visibility"]) == ("Exam Rules", "staff")  # inherited
    assert (await get_doc(db_session, v1.id)).status == "published"  # still live
    assert ingest_queue.queued == [uuid.UUID(v2["id"])]


async def test_version_numbers_keep_counting(staff_client, db_session, ws):
    v1 = await make_document(db_session, ws, status="draft")
    r2 = await upload(staff_client, name="exam_rules_v1.pdf", path=f"/documents/{v1.id}/versions")
    r3 = await upload(staff_client, name="exam_rules_v2.pdf", path=f"/documents/{v1.id}/versions")
    assert (r2.json()["version"], r3.json()["version"]) == (2, 3)


async def test_new_version_with_the_same_file_is_a_duplicate(staff_client):
    first = (await upload(staff_client)).json()
    r = await upload(staff_client, path=f"/documents/{first['id']}/versions")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "duplicate_file")


async def test_a_new_version_copies_the_live_version_not_the_clicked_one(
    staff_client, db_session, ws
):
    # 9C2 DO4: v1 "everyone" (replaced), v2 "staff" (live): a v3 started from v1's page must
    # stay staff-only like v2.
    v1 = await make_document(
        db_session,
        ws,
        title="Old title",
        visibility="everyone",
        status="replaced",
        doc_date=dt.date(2025, 1, 1),
    )
    await make_document(
        db_session,
        ws,
        title="Exam Rules (staff)",
        visibility="staff",
        status="published",
        doc_date=dt.date(2025, 6, 1),
        version=2,
        version_group_id=v1.version_group_id,
    )
    r = await upload(staff_client, name="exam_rules_v2.pdf", path=f"/documents/{v1.id}/versions")
    assert r.status_code == 201, r.text
    assert (r.json()["version"], r.json()["title"], r.json()["visibility"]) == (
        3,
        "Exam Rules (staff)",
        "staff",
    )


async def test_two_versions_at_once_get_a_clear_409(staff_client, db_session, ws, monkeypatch):
    # 9C2 DO10: the second of two simultaneous uploads hit the version unique key -> 500
    # (or "already uploaded", which was wrong)
    import app.api.documents as documents

    v1 = await make_document(db_session, ws, status="draft")
    real_lock = documents._lock_group

    async def stale_lock(session, current, group_id):
        rows = await real_lock(session, current, group_id)
        await make_document(  # the other upload committed v2 meanwhile
            db_session, ws, status="draft", version=2, version_group_id=v1.version_group_id
        )
        return rows

    monkeypatch.setattr(documents, "_lock_group", stale_lock)
    r = await upload(staff_client, name="exam_rules_v2.pdf", path=f"/documents/{v1.id}/versions")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "version_conflict")
