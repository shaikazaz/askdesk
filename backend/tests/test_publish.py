"""Publish, replace, unpublish and delete (SPEC B2, B4, B5, B7, A9)."""

import asyncio
import datetime as dt
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_session
from app.models import AuditLog, Document, VerifiedAnswer, VerifiedAnswerSource
from app.services import audit
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.doc_helpers import chunks_of, get_doc, ingest, upload
from tests.factories import make_document, make_workspace

DAY = dt.date(2025, 7, 1)
PII = {"counts": {"phone": 1, "email": 0, "roll_number": 0}, "samples": []}


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, email_domain="college.edu")


@pytest.fixture
async def staff(db_session, ws):
    return await make_active_user(db_session, ws, role="staff")


@pytest.fixture
async def staff_client(db_client, db_session, settings, staff):
    return await log_in(db_client, db_session, settings, staff)


async def post(client, path):
    return await client.post(path, headers=csrf(client))


async def make_answer(session, ws, doc, status="approved") -> VerifiedAnswer:
    answer = VerifiedAnswer(
        workspace_id=ws.id,
        question="When are hall tickets issued?",
        answer="3 days before.",
        status=status,
    )
    session.add(answer)
    await session.flush()
    if doc is not None:
        session.add(
            VerifiedAnswerSource(
                workspace_id=ws.id, verified_answer_id=answer.id, document_id=doc.id
            )
        )
        await session.flush()
    return answer


async def answer_state(session, answer) -> tuple[str, str | None]:
    row = await session.get(VerifiedAnswer, answer.id, populate_existing=True)
    return row.status, row.review_reason


async def audit_actions(session, ws) -> list[tuple[str, uuid.UUID]]:
    rows = await session.execute(
        select(AuditLog.action, AuditLog.target_id)
        .where(AuditLog.workspace_id == ws.id)
        .order_by(AuditLog.created_at, AuditLog.action)
    )
    return [tuple(r) for r in rows]


# --- publish (B4, B7) ----------------------------------------------------------------------


async def test_publish_a_draft(staff_client, db_session, ws, staff):
    doc = await make_document(db_session, ws, status="draft", doc_date=DAY)
    r = await post(staff_client, f"/documents/{doc.id}/publish")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "published"
    assert r.json()["published_at"] is not None
    saved = await get_doc(db_session, doc.id)
    assert saved.published_by == staff.id
    log = (
        await db_session.execute(select(AuditLog).where(AuditLog.target_id == doc.id))
    ).scalar_one()
    assert (log.action, log.actor_user_id, log.details["replaces"]) == ("publish", staff.id, None)


async def test_doc_date_is_required_to_publish(staff_client, db_session, ws):
    doc = await make_document(db_session, ws, status="draft")
    r = await post(staff_client, f"/documents/{doc.id}/publish")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "doc_date_required")
    assert (await get_doc(db_session, doc.id)).status == "draft"


async def test_personal_data_blocks_publishing_until_confirmed(staff_client, db_session, ws):
    doc = await make_document(db_session, ws, status="draft", doc_date=DAY, pii_findings=PII)
    r = await post(staff_client, f"/documents/{doc.id}/publish")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "personal_data_not_confirmed")
    assert (
        await post(staff_client, f"/documents/{doc.id}/confirm-personal-data")
    ).status_code == 200
    assert (await post(staff_client, f"/documents/{doc.id}/publish")).status_code == 200


@pytest.mark.parametrize("status", ["processing", "failed", "published", "replaced", "unpublished"])
async def test_only_drafts_can_be_published(staff_client, db_session, ws, status):
    doc = await make_document(db_session, ws, status=status, doc_date=DAY)
    r = await post(staff_client, f"/documents/{doc.id}/publish")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "invalid_status_change")
    assert (await get_doc(db_session, doc.id)).status == status


# --- replace (B5) --------------------------------------------------------------------------


async def test_publishing_a_new_version_replaces_the_old_one(staff_client, db_session, ws):
    v1 = await make_document(db_session, ws, status="published", doc_date=DAY, title="Exam Rules")
    approved = await make_answer(db_session, ws, v1, "approved")
    proposed = await make_answer(db_session, ws, v1, "proposed")
    rejected = await make_answer(db_session, ws, v1, "rejected")
    unrelated = await make_answer(db_session, ws, await make_document(db_session, ws))
    v2 = await make_document(
        db_session,
        ws,
        status="draft",
        doc_date=dt.date(2025, 12, 1),
        version_group_id=v1.version_group_id,
        version=2,
        title="Exam Rules",
    )

    r = await post(staff_client, f"/documents/{v2.id}/publish")
    assert r.status_code == 200, r.text
    assert (await get_doc(db_session, v1.id)).status == "replaced"
    assert (await get_doc(db_session, v2.id)).status == "published"
    reason = 'Source "Exam Rules" (version 1) was replaced by version 2.'
    assert await answer_state(db_session, approved) == ("needs_review", reason)
    assert await answer_state(db_session, proposed) == ("needs_review", reason)
    assert await answer_state(db_session, rejected) == ("rejected", None)
    assert await answer_state(db_session, unrelated) == ("approved", None)

    logs = (
        await db_session.execute(select(AuditLog).where(AuditLog.workspace_id == ws.id))
    ).scalars()
    by_action = {log.action: log for log in logs}
    assert by_action["replace"].target_id == v1.id
    assert by_action["replace"].details["verified_answers_needing_review"] == 2
    assert by_action["publish"].details["replaces"] == str(v1.id)


async def test_full_replace_flow_through_the_api(staff_client, db_session, storage, settings):
    """upload v1 -> draft -> publish -> upload v2 -> draft -> publish: v1 shows "replaced"."""
    v1 = (await upload(staff_client, title="Exam Rules", doc_date="2025-07-01")).json()
    await ingest(db_session, storage, settings, v1["id"])
    assert (await post(staff_client, f"/documents/{v1['id']}/publish")).status_code == 200
    v2 = (
        await upload(
            staff_client,
            name="exam_rules_v2.pdf",
            path=f"/documents/{v1['id']}/versions",
            doc_date="2025-12-01",
        )
    ).json()
    await ingest(db_session, storage, settings, v2["id"])
    r = await post(staff_client, f"/documents/{v2['id']}/publish")
    assert r.status_code == 200
    statuses = {
        d["version"]: d["status"]
        for d in (
            await staff_client.get(
                "/documents", params={"version_group_id": v1["version_group_id"]}
            )
        ).json()
    }
    assert statuses == {1: "replaced", 2: "published"}
    new_chunks = " ".join(c.content for c in await chunks_of(db_session, v2["id"]))
    assert "80% attendance" in new_chunks


async def test_an_older_version_cannot_replace_a_newer_one(staff_client, db_session, ws):
    v1 = await make_document(db_session, ws, status="draft", doc_date=DAY)
    await make_document(
        db_session,
        ws,
        status="published",
        doc_date=DAY,
        version_group_id=v1.version_group_id,
        version=2,
    )
    r = await post(staff_client, f"/documents/{v1.id}/publish")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "newer_version_published")


async def test_replace_is_all_or_nothing(
    app, db_client, db_session, ws, staff, settings, monkeypatch
):
    """If anything fails after the old version was marked replaced, nothing is saved."""
    v1 = await make_document(db_session, ws, status="published", doc_date=DAY)
    v2 = await make_document(
        db_session,
        ws,
        status="draft",
        doc_date=DAY,
        version_group_id=v1.version_group_id,
        version=2,
    )
    answer = await make_answer(db_session, ws, v1)
    client = await log_in(db_client, db_session, settings, staff)
    await db_session.commit()

    async def rollback_on_error():  # like the real get_session: no commit, no changes
        try:
            yield db_session
        except Exception:
            await db_session.rollback()
            raise

    app.dependency_overrides[get_session] = rollback_on_error
    real_record = audit.record

    def failing_record(session, **kw):
        if kw["action"] == "publish":
            raise RuntimeError("disk full")
        return real_record(session, **kw)

    monkeypatch.setattr(audit, "record", failing_record)
    # The rollback expires loaded objects, so keep their ids.
    v1_id, v2_id, answer_id, ws_id = v1.id, v2.id, answer.id, ws.id
    r = await post(client, f"/documents/{v2_id}/publish")
    assert r.status_code == 500
    assert (await get_doc(db_session, v1_id)).status == "published"
    assert (await get_doc(db_session, v2_id)).status == "draft"
    saved = await db_session.get(VerifiedAnswer, answer_id, populate_existing=True)
    assert saved.status == "approved"
    logs = await db_session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.workspace_id == ws_id)
    )
    assert logs == 0


async def test_publish_waits_for_the_version_group_lock(app, db_engine, settings):
    """Real row lock: while another transaction holds the group, publishing waits."""
    async with AsyncSession(db_engine, expire_on_commit=False) as setup:
        ws = await make_workspace(setup)
        staff = await make_active_user(setup, ws, role="staff")
        v1 = await make_document(setup, ws, status="published", doc_date=DAY)
        v2 = await make_document(
            setup, ws, status="draft", doc_date=DAY, version_group_id=v1.version_group_id, version=2
        )
        await setup.commit()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
            async with AsyncSession(db_engine) as login_session:
                await log_in(client, login_session, settings, staff)
                await login_session.commit()
            async with db_engine.connect() as holder:
                tx = await holder.begin()
                await holder.execute(
                    select(Document.id).where(Document.id == v1.id).with_for_update()
                )
                request = asyncio.create_task(post(client, f"/documents/{v2.id}/publish"))
                await asyncio.sleep(0.5)
                assert not request.done()  # blocked by the lock
                await tx.rollback()
            response = await asyncio.wait_for(request, timeout=10)
            assert response.status_code == 200, response.text
        async with AsyncSession(db_engine) as check:
            assert (await check.get(Document, v1.id)).status == "replaced"
    finally:
        async with db_engine.begin() as conn:
            await conn.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": ws.id})


# --- unpublish and delete ------------------------------------------------------------------


async def test_unpublish(staff_client, db_session, ws):
    doc = await make_document(db_session, ws, status="published", doc_date=DAY, title="Fees")
    answer = await make_answer(db_session, ws, doc)
    r = await post(staff_client, f"/documents/{doc.id}/unpublish")
    assert (r.status_code, r.json()["status"]) == (200, "unpublished")
    assert await answer_state(db_session, answer) == (
        "needs_review",
        'Source "Fees" was unpublished.',
    )
    assert await audit_actions(db_session, ws) == [("unpublish", doc.id)]


@pytest.mark.parametrize("status", ["processing", "draft", "failed", "replaced", "unpublished"])
async def test_only_published_documents_can_be_unpublished(staff_client, db_session, ws, status):
    doc = await make_document(db_session, ws, status=status, doc_date=DAY)
    r = await post(staff_client, f"/documents/{doc.id}/unpublish")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "invalid_status_change")
    assert await audit_actions(db_session, ws) == []


async def test_delete_removes_row_chunks_and_file(staff_client, db_session, storage, settings, ws):
    doc_id = (await upload(staff_client)).json()["id"]
    await ingest(db_session, storage, settings, doc_id)
    key = (await get_doc(db_session, doc_id)).storage_key
    assert len(await chunks_of(db_session, doc_id)) > 0

    r = await staff_client.delete(f"/documents/{doc_id}", headers=csrf(staff_client))
    assert r.status_code == 204
    assert await get_doc(db_session, doc_id) is None
    assert await chunks_of(db_session, doc_id) == []
    assert not storage.exists(key)
    assert await audit_actions(db_session, ws) == [("delete", uuid.UUID(doc_id))]
    assert (await staff_client.get(f"/documents/{doc_id}")).status_code == 404


async def test_delete_marks_linked_answers_for_review(staff_client, db_session, ws):
    doc = await make_document(db_session, ws, status="published", doc_date=DAY, title="Fees")
    answer = await make_answer(db_session, ws, doc)
    assert (
        await staff_client.delete(f"/documents/{doc.id}", headers=csrf(staff_client))
    ).status_code == 204
    assert await answer_state(db_session, answer) == ("needs_review", 'Source "Fees" was deleted.')


async def test_audit_entries_show_in_the_admin_log(
    staff_client, db_session, ws, settings, make_client
):
    doc = await make_document(db_session, ws, status="draft", doc_date=DAY)
    await post(staff_client, f"/documents/{doc.id}/publish")
    admin = await log_in(
        make_client(), db_session, settings, await make_active_user(db_session, ws, role="admin")
    )
    logs = (await admin.get("/admin/audit-logs")).json()
    assert [(entry["action"], entry["target_type"]) for entry in logs] == [("publish", "document")]
