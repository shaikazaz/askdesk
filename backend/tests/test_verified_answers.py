"""Verified answers (SPEC F2): propose with sources or as a knowledge gap, approval by a
DIFFERENT staff member (self-approval -> 403), reject, edit = new revision that needs
approval again, archive, and the audit trail for each."""

import uuid

import pytest
from sqlalchemy import select

from app.models import AuditLog, Escalation, VerifiedAnswer
from app.providers.base import EmbeddingError
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_document, make_workspace
from tests.search_helpers import DAY, EMBEDDER

Q = "When are hall tickets issued?"
A = "Hall tickets are issued 3 days before the exam."


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, email_domain="college.edu")


@pytest.fixture
async def docs(db_session, ws):
    return {
        "rules": await make_document(
            db_session, ws, title="Exam rules", status="published", doc_date=DAY
        ),
        "calendar": await make_document(
            db_session, ws, title="Calendar", status="published", doc_date=DAY
        ),
        "draft": await make_document(db_session, ws, title="Draft", status="draft"),
        "replaced": await make_document(db_session, ws, title="Old", status="replaced"),
    }


@pytest.fixture
async def people(db_session, ws):
    return {
        "a": await make_active_user(db_session, ws, role="staff", email="a@college.edu"),
        "b": await make_active_user(db_session, ws, role="staff", email="b@college.edu"),
        "admin": await make_active_user(db_session, ws, role="admin", email="adm@college.edu"),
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


async def post(client, path, body=None):
    return await client.post(path, json=body, headers=csrf(client))


async def propose(client, docs, **body):
    body.setdefault("question", Q)
    body.setdefault("answer", A)
    body.setdefault("document_ids", [str(docs["rules"].id)])
    return await post(client, "/verified-answers", body)


async def actions(session, ws) -> list[str]:
    rows = await session.execute(
        select(AuditLog.action)
        .where(AuditLog.workspace_id == ws.id, AuditLog.target_type == "verified_answer")
        .order_by(AuditLog.created_at, AuditLog.id)
    )
    return list(rows.scalars())


async def proposed_by_a(as_user, docs) -> dict:
    response = await propose(await as_user("a"), docs)
    assert response.status_code == 201, response.text
    return response.json()


# --- propose ------------------------------------------------------------------------------


async def test_propose_saves_a_proposal_with_sources(as_user, db_session, ws, docs):
    body = await proposed_by_a(as_user, docs)
    assert body["status"] == "proposed"
    assert body["revision"] == 1 and body["group_id"] == body["id"]
    assert body["proposed_by_email"] == "a@college.edu"
    assert body["can_approve"] is False  # your own
    assert [s["title"] for s in body["sources"]] == ["Exam rules"]
    assert [r["revision"] for r in body["revisions"]] == [1]
    saved = await db_session.get(VerifiedAnswer, uuid.UUID(body["id"]))
    assert list(saved.question_embedding) == pytest.approx(EMBEDDER.vector(Q))
    assert await actions(db_session, ws) == ["propose"]


async def test_another_staff_member_sees_can_approve(as_user, docs):
    body = await proposed_by_a(as_user, docs)
    seen = (await (await as_user("b")).get(f"/verified-answers/{body['id']}")).json()
    assert seen["can_approve"] is True


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"question": "  "}, "validation_error"),
        ({"question": "q" * 501}, "validation_error"),
        ({"answer": ""}, "validation_error"),
        ({"document_ids": []}, "sources_required"),
        ({"document_ids": ["draft"]}, "source_not_published"),
        ({"document_ids": ["replaced"]}, "source_not_published"),
        ({"document_ids": [str(uuid.uuid4())]}, "source_not_found"),
        ({"document_ids": [str(uuid.uuid4()) for _ in range(11)]}, "too_many_sources"),
        ({"knowledge_gap": True, "document_ids": ["rules"]}, "validation_error"),
    ],
)
async def test_bad_proposals_are_422(as_user, db_session, ws, docs, change, code):
    if "document_ids" in change:
        change["document_ids"] = [
            str(docs[d].id) if d in docs else d for d in change["document_ids"]
        ]
    response = await propose(await as_user("a"), docs, **change)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == code
    assert (await db_session.execute(select(VerifiedAnswer))).first() is None


async def test_a_source_of_another_workspace_is_refused(as_user, db_session, docs):
    other = await make_document(
        db_session, await make_workspace(db_session), status="published", doc_date=DAY
    )
    response = await propose(await as_user("a"), docs, document_ids=[str(other.id)])
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "source_not_found"


async def test_an_escalation_of_another_workspace_is_404(as_user, db_session, docs):
    other_ws = await make_workspace(db_session)
    stranger = await make_active_user(db_session, other_ws)
    e = Escalation(workspace_id=other_ws.id, user_id=stranger.id, question="x")
    db_session.add(e)
    await db_session.flush()
    response = await propose(await as_user("a"), docs, escalation_id=str(e.id))
    assert response.status_code == 404


async def test_a_proposal_can_link_its_escalation(as_user, db_session, ws, people, docs):
    e = Escalation(workspace_id=ws.id, user_id=people["member"].id, question=Q)
    db_session.add(e)
    await db_session.flush()
    response = await propose(await as_user("a"), docs, escalation_id=str(e.id))
    assert response.json()["escalation_id"] == str(e.id)


async def test_embedding_failure_is_503_and_saves_nothing(app, as_user, db_session, docs):
    class Down:
        async def embed(self, texts):
            raise EmbeddingError("ollama down")

    app.state.embedder = Down()
    response = await propose(await as_user("a"), docs)
    assert response.status_code == 503
    assert (await db_session.execute(select(VerifiedAnswer))).first() is None


# --- approve and reject -------------------------------------------------------------------


async def test_self_approval_is_403(as_user, db_session, ws, docs):
    body = await proposed_by_a(as_user, docs)
    response = await post(await as_user("a"), f"/verified-answers/{body['id']}/approve")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "self_approval"
    saved = await db_session.get(VerifiedAnswer, uuid.UUID(body["id"]), populate_existing=True)
    assert saved.status == "proposed" and saved.approved_by is None
    assert await actions(db_session, ws) == ["propose"]


async def test_an_admin_who_proposed_cant_approve_either(as_user, docs):
    body = (await propose(await as_user("admin"), docs)).json()
    response = await post(await as_user("admin"), f"/verified-answers/{body['id']}/approve")
    assert response.status_code == 403


async def test_a_different_staff_member_approves(as_user, db_session, ws, docs):
    body = await proposed_by_a(as_user, docs)
    response = await post(await as_user("b"), f"/verified-answers/{body['id']}/approve")
    assert response.status_code == 200, response.text
    approved = response.json()
    assert approved["status"] == "approved"
    assert approved["approved_by_email"] == "b@college.edu"
    assert approved["proposed_by_email"] == "a@college.edu"
    assert approved["approved_at"] is not None
    assert await actions(db_session, ws) == ["propose", "approve"]
    again = await post(await as_user("admin"), f"/verified-answers/{body['id']}/approve")
    assert again.status_code == 409


async def test_reject_with_a_reason(as_user, db_session, ws, docs):
    body = await proposed_by_a(as_user, docs)
    response = await post(
        await as_user("b"), f"/verified-answers/{body['id']}/reject", {"reason": "Wrong date."}
    )
    assert response.status_code == 200
    rejected = response.json()
    assert rejected["status"] == "rejected"
    assert rejected["rejected_by_email"] == "b@college.edu"
    assert rejected["reject_reason"] == "Wrong date."
    assert await actions(db_session, ws) == ["propose", "reject"]
    approve = await post(await as_user("admin"), f"/verified-answers/{body['id']}/approve")
    assert approve.status_code == 409
    reject_again = await post(await as_user("admin"), f"/verified-answers/{body['id']}/reject")
    assert reject_again.status_code == 409


async def test_the_proposer_may_withdraw_by_rejecting(as_user, docs):
    body = await proposed_by_a(as_user, docs)
    response = await post(await as_user("a"), f"/verified-answers/{body['id']}/reject")
    assert response.status_code == 200
    assert response.json()["reject_reason"] is None


async def test_approval_needs_published_sources_still(as_user, db_session, docs):
    body = await proposed_by_a(as_user, docs)
    response = await post(
        await as_user("b"),
        f"/verified-answers/{body['id']}/approve",
        {"document_ids": [str(docs["draft"].id)]},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "source_not_published"


async def test_the_approver_may_pick_other_sources(as_user, docs):
    body = await proposed_by_a(as_user, docs)
    response = await post(
        await as_user("b"),
        f"/verified-answers/{body['id']}/approve",
        {"document_ids": [str(docs["calendar"].id)]},
    )
    assert [s["title"] for s in response.json()["sources"]] == ["Calendar"]


# --- edit = new revision ------------------------------------------------------------------


async def approved_answer(as_user, docs) -> dict:
    body = await proposed_by_a(as_user, docs)
    return (await post(await as_user("b"), f"/verified-answers/{body['id']}/approve")).json()


async def edit(client, answer_id, docs, **body):
    body.setdefault("question", Q)
    body.setdefault("answer", "Hall tickets are issued 5 days before the exam.")
    body.setdefault("document_ids", [str(docs["rules"].id)])
    return await post(client, f"/verified-answers/{answer_id}/revisions", body)


async def test_edit_creates_a_revision_that_needs_approval_again(as_user, db_session, ws, docs):
    v1 = await approved_answer(as_user, docs)
    response = await edit(await as_user("b"), v1["id"], docs)
    assert response.status_code == 201, response.text
    v2 = response.json()
    assert v2["status"] == "proposed" and v2["revision"] == 2
    assert v2["group_id"] == v1["group_id"] and v2["id"] != v1["id"]
    assert v2["proposed_by_email"] == "b@college.edu"
    assert [(r["revision"], r["status"]) for r in v2["revisions"]] == [
        (2, "proposed"),
        (1, "approved"),  # still served until the edit is approved
    ]
    # b edited it, so b can't approve the edit, even though b approved revision 1
    own = await post(await as_user("b"), f"/verified-answers/{v2['id']}/approve")
    assert own.status_code == 403
    approved = await post(await as_user("a"), f"/verified-answers/{v2['id']}/approve")
    assert approved.status_code == 200
    assert [(r["revision"], r["status"]) for r in approved.json()["revisions"]] == [
        (2, "approved"),
        (1, "archived"),
    ]
    assert await actions(db_session, ws) == ["propose", "approve", "edit", "approve"]


async def test_a_second_edit_replaces_the_pending_one(as_user, db_session, docs):
    v1 = await approved_answer(as_user, docs)
    v2 = (await edit(await as_user("a"), v1["id"], docs)).json()
    v3 = (await edit(await as_user("b"), v2["id"], docs, answer="Four days before.")).json()
    statuses = [(r["revision"], r["status"]) for r in v3["revisions"]]
    assert statuses == [(3, "proposed"), (2, "archived"), (1, "approved")]
    pending = await db_session.execute(
        select(VerifiedAnswer).where(
            VerifiedAnswer.group_id == uuid.UUID(v1["group_id"]),
            VerifiedAnswer.status == "proposed",
        )
    )
    assert len(pending.all()) == 1


async def test_an_archived_revision_cant_be_edited(as_user, docs):
    v1 = await approved_answer(as_user, docs)
    await post(await as_user("a"), f"/verified-answers/{v1['id']}/archive")
    response = await edit(await as_user("a"), v1["id"], docs)
    assert response.status_code == 409


async def test_bad_edits_are_422(as_user, docs):
    v1 = await approved_answer(as_user, docs)
    client = await as_user("a")
    assert (await edit(client, v1["id"], docs, answer=" ")).status_code == 422
    no_sources = await edit(client, v1["id"], docs, document_ids=[])
    assert no_sources.status_code == 422


# --- knowledge gaps and archive -----------------------------------------------------------


async def test_a_knowledge_gap_is_recorded_and_never_approved(as_user, db_session, ws, docs):
    response = await propose(
        await as_user("a"),
        docs,
        question="Is there a hostel curfew on Sundays?",
        answer="No document mentions Sunday curfew.",
        document_ids=[],
        knowledge_gap=True,
    )
    assert response.status_code == 201
    gap = response.json()
    assert gap["is_knowledge_gap"] is True and gap["sources"] == []
    assert gap["can_approve"] is False
    approve = await post(await as_user("b"), f"/verified-answers/{gap['id']}/approve")
    assert approve.status_code == 409
    assert approve.json()["error"]["code"] == "knowledge_gap"
    reject = await post(await as_user("b"), f"/verified-answers/{gap['id']}/reject")
    assert reject.status_code == 409
    assert await actions(db_session, ws) == ["knowledge_gap"]


async def test_answering_a_gap_closes_it_on_approval(as_user, docs):
    gap = (
        await propose(
            await as_user("a"),
            docs,
            question="Hostel curfew?",
            answer="",
            knowledge_gap=True,
            document_ids=[],
        )
    ).json()
    answer = (await edit(await as_user("a"), gap["id"], docs, question="Hostel curfew?")).json()
    assert answer["is_knowledge_gap"] is False and answer["revision"] == 2
    statuses = [(r["revision"], r["status"]) for r in answer["revisions"]]
    assert statuses == [(2, "proposed"), (1, "proposed")]  # the gap stays open until approval
    approved = (await post(await as_user("b"), f"/verified-answers/{answer['id']}/approve")).json()
    assert [(r["revision"], r["status"]) for r in approved["revisions"]] == [
        (2, "approved"),
        (1, "archived"),
    ]


async def test_archive_stops_an_answer_and_closes_a_gap(as_user, db_session, ws, docs):
    v1 = await approved_answer(as_user, docs)
    response = await post(await as_user("a"), f"/verified-answers/{v1['id']}/archive")
    assert response.json()["status"] == "archived"
    again = await post(await as_user("a"), f"/verified-answers/{v1['id']}/archive")
    assert again.status_code == 409
    assert (await actions(db_session, ws))[-1] == "archive"


# --- lists and isolation ------------------------------------------------------------------


async def test_list_filters_by_status_and_kind(as_user, docs):
    approved = await approved_answer(as_user, docs)
    pending = await proposed_by_a(as_user, docs)
    gap = (
        await propose(
            await as_user("a"), docs, question="Curfew?", document_ids=[], knowledge_gap=True
        )
    ).json()
    client = await as_user("b")

    async def ids(**params):
        return [a["id"] for a in (await client.get("/verified-answers", params=params)).json()]

    assert await ids() == [approved["id"], pending["id"], gap["id"]]  # oldest first
    assert await ids(status="approved") == [approved["id"]]
    assert await ids(status="proposed", kind="answer") == [pending["id"]]
    assert await ids(kind="gap") == [gap["id"]]
    bad = await client.get("/verified-answers", params={"status": "done"})
    assert bad.status_code == 422


async def test_another_workspace_sees_nothing(make_client, db_session, settings, as_user, docs):
    body = await proposed_by_a(as_user, docs)
    stranger = await make_active_user(db_session, await make_workspace(db_session), role="staff")
    client = await log_in(make_client(), db_session, settings, stranger)
    assert (await client.get("/verified-answers")).json() == []
    assert (await client.get(f"/verified-answers/{body['id']}")).status_code == 404
    for action in ("approve", "reject", "archive"):
        response = await post(client, f"/verified-answers/{body['id']}/{action}")
        assert response.status_code == 404
    assert (await edit(client, body["id"], docs)).status_code == 404


async def test_members_cant_propose_or_approve(as_user, docs):
    body = await proposed_by_a(as_user, docs)
    member = await as_user("member")
    assert (await propose(member, docs)).status_code == 403
    response = await post(member, f"/verified-answers/{body['id']}/approve")
    assert response.status_code == 403


async def test_a_relative_date_question_cannot_be_proposed_or_approved(
    as_user, db_session, ws, docs
):
    # 9C C1
    refused = await propose(await as_user("a"), docs, question="Is tomorrow a holiday?")
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "relative_date"
    old = VerifiedAnswer(  # an old proposal from before the rule
        workspace_id=ws.id,
        question="Holidays this year?",
        answer="See the list.",
        status="proposed",
        proposed_by=None,
    )
    db_session.add(old)
    await db_session.flush()
    old.group_id = old.id
    await db_session.flush()
    b = await as_user("b")
    response = await post(b, f"/verified-answers/{old.id}/approve")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "relative_date"


# --- 9C2 TR3, TR4, TR8 ---------------------------------------------------------------------------


async def test_one_escalation_gets_one_verified_answer(as_user, db_session, ws, people, docs):
    e = Escalation(workspace_id=ws.id, user_id=people["member"].id, question="Hall tickets?")
    db_session.add(e)
    await db_session.flush()
    a = await as_user("a")
    assert (await propose(a, docs, escalation_id=str(e.id))).status_code == 201
    second = await propose(await as_user("b"), docs, escalation_id=str(e.id))
    assert (second.status_code, second.json()["error"]["code"]) == (409, "already_proposed")


async def test_approving_an_answer_closes_the_gap_of_its_escalation(
    as_user, db_session, ws, people, docs
):
    e = Escalation(workspace_id=ws.id, user_id=people["member"].id, question="Hall tickets?")
    db_session.add(e)
    await db_session.flush()
    gap = await propose(
        await as_user("a"), docs, escalation_id=str(e.id), knowledge_gap=True, document_ids=[]
    )
    assert gap.status_code == 201, gap.text
    answer = (await propose(await as_user("a"), docs, escalation_id=str(e.id))).json()
    assert (
        await post(await as_user("b"), f"/verified-answers/{answer['id']}/approve")
    ).status_code == 200
    saved = await db_session.get(VerifiedAnswer, uuid.UUID(gap.json()["id"]))
    await db_session.refresh(saved)
    assert saved.status == "archived"  # TR3: no longer an open gap


async def test_an_old_revision_cannot_be_approved_over_a_newer_edit(as_user, db_session, ws, docs):
    v1 = await approved_answer(as_user, docs)
    v2 = (await edit(await as_user("b"), v1["id"], docs)).json()
    old = await db_session.get(VerifiedAnswer, uuid.UUID(v1["id"]))
    old.status = "needs_review"
    await db_session.flush()
    response = await post(await as_user("b"), f"/verified-answers/{v1['id']}/approve")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "newer_revision")
    assert (await db_session.get(VerifiedAnswer, uuid.UUID(v2["id"]))).status == "proposed"
