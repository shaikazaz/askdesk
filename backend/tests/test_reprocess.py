"""The reprocess command (C1): failed or draft documents go back to processing and are queued."""

import datetime as dt

import pytest

from app.reprocess import ReprocessError, reprocess, statuses
from tests.doc_helpers import get_doc
from tests.factories import make_document, make_workspace


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, slug="cse-test")


async def test_failed_documents_are_requeued(db_session, ws):
    failed = [
        await make_document(db_session, ws, status="failed", failure_reason="no text")
        for _ in range(3)
    ]
    draft = await make_document(db_session, ws, status="draft")
    published = await make_document(
        db_session, ws, status="published", doc_date=dt.date(2025, 1, 1)
    )
    other = await make_document(db_session, await make_workspace(db_session), status="failed")
    queued = []

    async def enqueue(doc_id):
        queued.append(doc_id)

    ids = await reprocess(db_session, "cse-test", "failed", enqueue)
    assert sorted(ids) == sorted(d.id for d in failed) == sorted(queued)
    for doc in failed:
        saved = await get_doc(db_session, doc.id)
        assert (saved.status, saved.failure_reason) == ("processing", None)
    assert (await get_doc(db_session, draft.id)).status == "draft"
    assert (await get_doc(db_session, published.id)).status == "published"
    assert (await get_doc(db_session, other.id)).status == "failed"  # other workspace untouched
    assert await statuses(db_session, ids) == {"processing": 3}


async def test_drafts_can_be_reprocessed_too(db_session, ws):
    draft = await make_document(db_session, ws, status="draft")

    async def enqueue(doc_id):
        pass

    assert await reprocess(db_session, "cse-test", "draft", enqueue) == [draft.id]


async def test_published_documents_are_refused(db_session, ws):
    async def enqueue(doc_id):
        pass

    with pytest.raises(ReprocessError):
        await reprocess(db_session, "cse-test", "published", enqueue)
    with pytest.raises(ReprocessError, match="no workspace"):
        await reprocess(db_session, "nope", "failed", enqueue)
