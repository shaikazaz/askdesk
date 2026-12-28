"""needs_review (SPEC F4, B5): when a source document is replaced, unpublished or deleted, its
verified answers become needs_review and are not served until a staff member (not the
proposer) re-approves them. Re-approval moves each source to the published version.
Also the knowledge-gap list for staff."""

import uuid

import pytest
from sqlalchemy import select

from app.models import VerifiedAnswer
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.doc_helpers import fixture_bytes
from tests.factories import make_document, make_workspace
from tests.search_helpers import DAY, add_chunk

Q = "When are hall tickets issued?"


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, email_domain="college.edu")


@pytest.fixture
async def people(db_session, ws):
    return {
        "a": await make_active_user(db_session, ws, role="staff", email="a@college.edu"),
        "b": await make_active_user(db_session, ws, role="staff", email="b@college.edu"),
        "member": await make_active_user(db_session, ws, email="m@college.edu"),
    }


@pytest.fixture
async def as_user(make_client, db_session, settings, people):
    clients = {}

    async def _as(who: str):
        if who not in clients:
            clients[who] = await log_in(make_client(), db_session, settings, people[who])
        return clients[who]

    return _as


@pytest.fixture
async def rules_v1(db_session, ws):
    doc = await make_document(db_session, ws, title="Exam rules", status="published", doc_date=DAY)
    await add_chunk(db_session, doc, "Hall tickets are issued 3 days before the exam.")
    return doc


async def post(client, path, body=None):
    return await client.post(path, json=body, headers=csrf(client))


async def approved_answer(as_user, doc) -> dict:
    proposal = await post(
        await as_user("a"),
        "/verified-answers",
        {"question": Q, "answer": "3 days before the exam.", "document_ids": [str(doc.id)]},
    )
    approved = await post(await as_user("b"), f"/verified-answers/{proposal.json()['id']}/approve")
    assert approved.status_code == 200, approved.text
    return approved.json()


async def new_version(db_session, ws, v1):
    """Staff upload a new version (the draft that publishing will make current)."""
    v2 = await make_document(
        db_session,
        ws,
        title="Exam rules",
        status="draft",
        doc_date=DAY,
        version=2,
        version_group_id=v1.version_group_id,
    )
    await add_chunk(db_session, v2, "Hall tickets are issued 5 days before the exam.")
    return v2


async def answer_type_for_member(app, as_user, question=Q) -> str:
    use_llm(app, "Hall tickets are issued 5 days before the exam [S1].")
    _, events = await ask(await as_user("member"), question)
    return last(events)["answer_type"]


async def test_replacing_the_source_stops_the_answer_until_re_approval(
    app, as_user, db_session, ws, rules_v1
):
    answer = await approved_answer(as_user, rules_v1)
    assert await answer_type_for_member(app, as_user) == "verified"

    v2 = await new_version(db_session, ws, rules_v1)
    published = await post(await as_user("b"), f"/documents/{v2.id}/publish")
    assert published.status_code == 200

    detail = (await (await as_user("a")).get(f"/verified-answers/{answer['id']}")).json()
    assert detail["status"] == "needs_review"
    assert "replaced by version 2" in detail["review_reason"]
    [source] = detail["sources"]
    assert source["status"] == "replaced"
    assert source["published_version_id"] == str(v2.id)  # the UI shows "now version 2"
    listed = (
        await (await as_user("a")).get("/verified-answers", params={"status": "needs_review"})
    ).json()
    assert [a["id"] for a in listed] == [answer["id"]]

    assert await answer_type_for_member(app, as_user) == "answer"  # not served: normal search

    # the proposer can't re-approve their own answer
    own = await post(await as_user("a"), f"/verified-answers/{answer['id']}/approve")
    assert own.status_code == 403
    # another staff member re-approves: the source moves to version 2
    again = await post(await as_user("b"), f"/verified-answers/{answer['id']}/approve")
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["status"] == "approved" and body["review_reason"] is None
    assert [(s["document_id"], s["status"]) for s in body["sources"]] == [(str(v2.id), "published")]
    assert await answer_type_for_member(app, as_user) == "verified"


async def test_unpublishing_the_source_needs_new_sources(app, as_user, db_session, ws, rules_v1):
    answer = await approved_answer(as_user, rules_v1)
    response = await post(await as_user("b"), f"/documents/{rules_v1.id}/unpublish")
    assert response.status_code == 200
    detail = (await (await as_user("b")).get(f"/verified-answers/{answer['id']}")).json()
    assert detail["status"] == "needs_review"
    assert "unpublished" in detail["review_reason"]

    no_version = await post(await as_user("b"), f"/verified-answers/{answer['id']}/approve")
    assert no_version.status_code == 409
    assert no_version.json()["error"]["code"] == "source_not_published"

    other = await make_document(
        db_session, ws, title="Exam guide", status="published", doc_date=DAY
    )
    picked = await post(
        await as_user("b"),
        f"/verified-answers/{answer['id']}/approve",
        {"document_ids": [str(other.id)]},
    )
    assert picked.status_code == 200
    assert [s["title"] for s in picked.json()["sources"]] == ["Exam guide"]


async def test_deleting_the_source_leaves_no_sources(as_user, db_session, ws, rules_v1):
    answer = await approved_answer(as_user, rules_v1)
    client = await as_user("b")
    deleted = await client.delete(f"/documents/{rules_v1.id}", headers=csrf(client))
    assert deleted.status_code == 204
    detail = (await client.get(f"/verified-answers/{answer['id']}")).json()
    assert detail["status"] == "needs_review" and detail["sources"] == []
    response = await post(client, f"/verified-answers/{answer['id']}/approve")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "sources_required"


async def test_a_pending_proposal_also_needs_review(as_user, db_session, ws, rules_v1):
    proposal = await post(
        await as_user("a"),
        "/verified-answers",
        {"question": Q, "answer": "3 days.", "document_ids": [str(rules_v1.id)]},
    )
    v2 = await new_version(db_session, ws, rules_v1)
    await post(await as_user("b"), f"/documents/{v2.id}/publish")
    saved = await db_session.get(
        VerifiedAnswer, uuid.UUID(proposal.json()["id"]), populate_existing=True
    )
    assert saved.status == "needs_review"


async def test_other_answers_are_not_touched(as_user, db_session, ws, rules_v1):
    calendar = await make_document(
        db_session, ws, title="Calendar", status="published", doc_date=DAY
    )
    kept = await approved_answer(as_user, calendar)
    await approved_answer(as_user, rules_v1)
    await post(await as_user("b"), f"/documents/{rules_v1.id}/unpublish")
    saved = await db_session.get(VerifiedAnswer, uuid.UUID(kept["id"]), populate_existing=True)
    assert saved.status == "approved"


async def test_the_new_version_upload_alone_changes_nothing(as_user, db_session, ws, rules_v1):
    """Only publishing the new version replaces the old one (SPEC B5)."""
    answer = await approved_answer(as_user, rules_v1)
    client = await as_user("b")
    response = await client.post(
        f"/documents/{rules_v1.id}/versions",
        files={"file": ("rules.pdf", fixture_bytes("exam_rules_v2.pdf"), "application/pdf")},
        headers=csrf(client),
    )
    assert response.status_code == 201
    saved = await db_session.get(VerifiedAnswer, uuid.UUID(answer["id"]), populate_existing=True)
    assert saved.status == "approved"


async def test_knowledge_gap_list(as_user, db_session, ws, rules_v1):
    gap = await post(
        await as_user("a"),
        "/verified-answers",
        {"question": "Is there a Sunday curfew?", "knowledge_gap": True},
    )
    closed = await post(
        await as_user("a"),
        "/verified-answers",
        {"question": "Is the gym open at night?", "knowledge_gap": True},
    )
    await post(await as_user("b"), f"/verified-answers/{closed.json()['id']}/archive")
    await approved_answer(as_user, rules_v1)
    open_gaps = (
        await (await as_user("b")).get(
            "/verified-answers", params={"kind": "gap", "status": "proposed"}
        )
    ).json()
    assert [g["question"] for g in open_gaps] == ["Is there a Sunday curfew?"]
    assert open_gaps[0]["id"] == gap.json()["id"]
    rows = await db_session.execute(select(VerifiedAnswer.is_knowledge_gap))
    assert sorted(rows.scalars()) == [False, True, True]


async def test_a_separate_corrigendum_flags_close_verified_answers(
    app, as_user, db_session, ws, rules_v1
):
    # 9C C2: a corrigendum is a NEW document (not a version of the answer's source), so only
    # the wording can tell that the answer may be stale. The fake bag-of-words embedder gives
    # lower similarities than bge-m3 (here 0.43 vs 0.10), so the test lowers the threshold.
    app.state.settings.VERIFIED_STALE_MIN_SIMILARITY = 0.3
    answer = await approved_answer(as_user, rules_v1)
    unrelated = await make_document(
        db_session, ws, title="Library rules", status="draft", doc_date=DAY
    )
    await add_chunk(db_session, unrelated, "Library books are lent for 14 days; the fine is Rs 2.")
    assert (await post(await as_user("b"), f"/documents/{unrelated.id}/publish")).status_code == 200
    detail = (await (await as_user("a")).get(f"/verified-answers/{answer['id']}")).json()
    assert detail["status"] == "approved"  # an unrelated document changes nothing

    fix = await make_document(db_session, ws, title="Circular 16", status="draft", doc_date=DAY)
    await add_chunk(db_session, fix, "Corrigendum: hall tickets are issued 7 days before the exam.")
    assert (await post(await as_user("b"), f"/documents/{fix.id}/publish")).status_code == 200
    detail = (await (await as_user("a")).get(f"/verified-answers/{answer['id']}")).json()
    assert detail["status"] == "needs_review"
    assert 'A new document "Circular 16"' in detail["review_reason"]
    listed = (
        await (await as_user("a")).get("/verified-answers", params={"status": "needs_review"})
    ).json()
    assert [a["id"] for a in listed] == [answer["id"]]  # in the staff review queue


async def test_the_close_answer_check_uses_the_measured_threshold(db_session, ws, rules_v1):
    from app.services.documents.publishing import STALE_MIN_SIMILARITY, mark_close_answers

    assert STALE_MIN_SIMILARITY == 0.55
    assert await mark_close_answers(db_session, ws.id, rules_v1, min_similarity=1.01) == 0
