"""GET /sources/{chunk_id}: the source viewer behind a citation chip (SPEC K1, D1, A1)."""

import uuid

import pytest

from tests.auth_helpers import log_in, make_active_user, make_guest
from tests.factories import make_workspace
from tests.search_helpers import DAY, add_chunk, make_doc_with_chunks

TEXT = "The DBMS exam is on Monday in hall B. Bring your ID card."


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session)


async def _chunk_of(db_session, ws, **doc_kw):
    doc = await make_doc_with_chunks(db_session, ws, [], **doc_kw)
    return await add_chunk(db_session, doc, TEXT, page=3, section="Exams", is_ocr=True)


async def test_member_reads_a_published_chunk(db_client, db_session, settings, ws):
    chunk = await _chunk_of(db_session, ws, title="Exam rules")
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    response = await db_client.get(f"/sources/{chunk.id}")
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "chunk_id": str(chunk.id),
        "document_id": str(chunk.document_id),
        "title": "Exam rules",
        "doc_date": DAY.isoformat(),
        "status": "published",
        "page": 3,
        "section": "Exams",
        "is_ocr": True,
        "content": TEXT,
    }


@pytest.mark.parametrize(
    ("status", "visibility"),
    [("draft", "everyone"), ("published", "staff"), ("replaced", "everyone"),
     ("unpublished", "everyone"), ("processing", "everyone"), ("failed", "everyone")],
)  # fmt: skip
async def test_member_never_opens_a_hidden_chunk(
    db_client, db_session, settings, ws, status, visibility
):
    chunk = await _chunk_of(db_session, ws, status=status, visibility=visibility)
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    response = await db_client.get(f"/sources/{chunk.id}", params={"preview_drafts": True})
    assert response.status_code == 404  # same as a missing id: nothing leaks
    assert TEXT not in response.text


async def test_guest_reads_demo_chunks_but_not_hidden_ones(db_client, db_session, settings):
    demo = await make_workspace(db_session, is_demo=True)
    public = await _chunk_of(db_session, demo)
    staff_only = await _chunk_of(db_session, demo, visibility="staff")
    draft = await _chunk_of(db_session, demo, status="draft")
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    assert (await db_client.get(f"/sources/{public.id}")).status_code == 200
    for hidden in (staff_only, draft):
        response = await db_client.get(f"/sources/{hidden.id}", params={"preview_drafts": True})
        assert response.status_code == 404


async def test_staff_sees_staff_only_and_drafts_only_in_preview(
    db_client, db_session, settings, ws
):
    staff_only = await _chunk_of(db_session, ws, visibility="staff")
    draft = await _chunk_of(db_session, ws, status="draft")
    replaced = await _chunk_of(db_session, ws, status="replaced")
    await log_in(
        db_client, db_session, settings, await make_active_user(db_session, ws, role="staff")
    )
    assert (await db_client.get(f"/sources/{staff_only.id}")).status_code == 200
    assert (await db_client.get(f"/sources/{draft.id}")).status_code == 404
    preview = await db_client.get(f"/sources/{draft.id}", params={"preview_drafts": True})
    assert preview.status_code == 200
    assert preview.json()["status"] == "draft"
    # Replaced versions stay hidden even from staff (SPEC D1).
    replaced_preview = await db_client.get(
        f"/sources/{replaced.id}", params={"preview_drafts": True}
    )
    assert replaced_preview.status_code == 404


async def test_another_workspace_chunk_is_404(db_client, db_session, settings, ws):
    other = await make_workspace(db_session)
    chunk = await _chunk_of(db_session, other)
    admin = await make_active_user(db_session, ws, role="admin")
    await log_in(db_client, db_session, settings, admin)
    assert (await db_client.get(f"/sources/{chunk.id}")).status_code == 404


async def test_unknown_and_bad_ids(db_client, db_session, settings, ws):
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    assert (await db_client.get(f"/sources/{uuid.uuid4()}")).status_code == 404
    assert (await db_client.get("/sources/not-a-uuid")).status_code == 422


async def test_must_be_logged_in(db_client, db_session, ws):
    chunk = await _chunk_of(db_session, ws)
    response = await db_client.get(f"/sources/{chunk.id}")
    assert response.status_code == 401
    assert TEXT not in response.text


async def test_source_reads_are_rate_limited(db_client, db_session, settings, ws, monkeypatch):
    from app.api import sources

    monkeypatch.setattr(sources, "SOURCES_PER_MINUTE", 2)
    chunk = await _chunk_of(db_session, ws)
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    codes = [(await db_client.get(f"/sources/{chunk.id}")).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


# --- 9D ST6: the whole page; and "What's new" ------------------------------------------------


async def test_the_whole_page_of_a_citation(db_client, db_session, settings, ws):
    doc = await make_doc_with_chunks(db_session, ws, [], title="Exam rules")
    first = await add_chunk(db_session, doc, "Part one of page 3.", page=3)
    await add_chunk(db_session, doc, "Part two of page 3.", page=3)
    await add_chunk(db_session, doc, "Page four text.", page=4)
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    body = (await db_client.get(f"/sources/{first.id}/page")).json()
    assert body["page"] == 3 and body["title"] == "Exam rules"
    assert body["content"] == "Part one of page 3.\n\nPart two of page 3."


@pytest.mark.parametrize(("status", "visibility"), [("draft", "everyone"), ("published", "staff")])
async def test_a_hidden_page_is_404(db_client, db_session, settings, ws, status, visibility):
    chunk = await _chunk_of(db_session, ws, status=status, visibility=visibility)
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    response = await db_client.get(f"/sources/{chunk.id}/page", params={"preview_drafts": True})
    assert response.status_code == 404 and TEXT not in response.text


async def test_whats_new_lists_the_newest_visible_documents(db_client, db_session, settings, ws):
    import datetime as dt

    await make_doc_with_chunks(
        db_session, ws, [], title="Circular 16", doc_date=dt.date(2026, 12, 15)
    )
    await make_doc_with_chunks(db_session, ws, [], title="Old notice", doc_date=dt.date(2025, 1, 1))
    await make_doc_with_chunks(
        db_session, ws, [], title="Staff memo", doc_date=dt.date(2026, 12, 16), visibility="staff"
    )
    await make_doc_with_chunks(
        db_session, ws, [], title="Draft circular", doc_date=dt.date(2026, 12, 17), status="draft"
    )
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    body = (await db_client.get("/whats-new")).json()
    assert [d["title"] for d in body] == ["Circular 16", "Old notice"]  # the filter applies
    assert body[0]["kind"] == "Circular"
