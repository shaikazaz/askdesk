"""Escalations (SPEC F1): ask a coordinator, staff queue, staff answer, email, response time.

Students only see their own escalations (IDOR: someone else's is 404). Guests can't
escalate; members can't see the queue (both also in the role matrix).
"""

import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from app.core.security import utcnow
from app.models import Conversation, Escalation, Message
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

EXAM = "The DBMS end semester exam is on 12 November 2025 in hall B."


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session, email_domain="college.edu")
    await make_doc_with_chunks(db_session, workspace, [EXAM], title="Exam timetable")
    return workspace


@pytest.fixture
async def people(db_session, ws):
    return {
        "student": await make_active_user(db_session, ws, email="ravi@college.edu"),
        "other": await make_active_user(db_session, ws, email="sita@college.edu"),
        "staff": await make_active_user(db_session, ws, role="staff", email="coord@college.edu"),
        "admin": await make_active_user(db_session, ws, role="admin"),
    }


@pytest.fixture
async def as_user(make_client, db_session, settings, people):
    """A separate logged-in client (own cookie jar) per person."""
    clients = {}

    async def _as(who: str):
        if who not in clients:
            clients[who] = await log_in(make_client(), db_session, settings, people[who])
        return clients[who]

    return _as


async def escalate(client, **body):
    return await client.post("/escalations", json=body, headers=csrf(client))


async def add_answer(
    session, ws, user, question="When is the DBMS exam?", *, tried=None, standalone=None
) -> Message:
    """A question and its assistant answer in one of `user`'s conversations."""
    conv = Conversation(workspace_id=ws.id, user_id=user.id, title=question)
    session.add(conv)
    await session.flush()
    now = utcnow()
    session.add(
        Message(
            workspace_id=ws.id,
            conversation_id=conv.id,
            role="user",
            content=question,
            standalone_question=standalone,
            created_at=now - dt.timedelta(seconds=5),
        )
    )
    answer = Message(
        workspace_id=ws.id,
        conversation_id=conv.id,
        role="assistant",
        content="I couldn't find this.",
        answer_type="not_found",
        sources_tried=tried or [],
        created_at=now,
    )
    session.add(answer)
    await session.flush()
    return answer


TRIED = [
    {
        "chunk_id": str(uuid.uuid4()),
        "document_id": str(uuid.uuid4()),
        "title": "Exam timetable",
        "doc_date": "2025-07-16",
        "page": 1,
        "section": None,
    }
]


# --- creating -----------------------------------------------------------------------------


async def test_a_not_found_answer_is_escalated_with_its_question_and_tried_sources(
    app, as_user, db_session
):
    client = await as_user("student")
    use_llm(app, "NOT_FOUND")
    _, events = await ask(client, "Is the DBMS exam open book?")
    done = last(events)
    assert done["answer_type"] == "not_found"

    response = await escalate(client, message_id=done["message_id"], note="Please reply soon")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["question"] == "Is the DBMS exam open book?"
    assert body["note"] == "Please reply soon"
    assert body["status"] == "open"
    assert "sources_tried" not in body and "asked_by_email" not in body  # student view

    saved = (await db_session.execute(select(Escalation))).scalar_one()
    assert [s["title"] for s in saved.sources_tried] == ["Exam timetable"]
    assert saved.sources_tried[0]["page"] == 1
    assert "content" not in saved.sources_tried[0]  # titles and places only, no chunk text


async def test_every_answer_saves_what_search_tried(app, as_user, db_session):
    client = await as_user("student")
    use_llm(app, "The exam is on 12 November 2025 [S1].")
    _, events = await ask(client, "When is the DBMS end semester exam?")
    assert last(events)["answer_type"] == "answer"
    message = await db_session.get(Message, uuid.UUID(last(events)["message_id"]))
    assert [s["title"] for s in message.sources_tried] == ["Exam timetable"]


async def test_a_follow_up_is_escalated_as_its_rewritten_question(as_user, db_session, ws, people):
    answer = await add_answer(
        db_session, ws, people["student"], "and the lab?", standalone="When is the DBMS lab exam?"
    )
    response = await escalate(await as_user("student"), message_id=str(answer.id))
    assert response.json()["question"] == "When is the DBMS lab exam?"


async def test_ask_a_coordinator_without_an_answer(as_user):
    response = await escalate(await as_user("student"), question="  Can I change my elective? ")
    assert response.status_code == 201
    assert response.json()["question"] == "Can I change my elective?"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"question": "   "},
        {"question": "x" * 501},
        {"question": "ok?", "note": "n" * 1001},
    ],
)
async def test_bad_escalations_are_422(as_user, db_session, body):
    response = await escalate(await as_user("student"), **body)
    assert response.status_code == 422
    assert (await db_session.execute(select(Escalation))).first() is None


async def test_escalating_someone_elses_answer_is_404(as_user, db_session, ws, people):
    theirs = await add_answer(db_session, ws, people["other"])
    client = await as_user("student")
    other = await escalate(client, message_id=str(theirs.id))
    missing = await escalate(client, message_id=str(uuid.uuid4()))
    assert other.status_code == missing.status_code == 404
    assert other.json()["error"]["message"] == missing.json()["error"]["message"]
    assert (await db_session.execute(select(Escalation))).first() is None


async def test_a_question_message_is_not_an_answer(as_user, db_session, ws, people):
    answer = await add_answer(db_session, ws, people["student"])
    question = (
        await db_session.execute(
            select(Message).where(
                Message.conversation_id == answer.conversation_id, Message.role == "user"
            )
        )
    ).scalar_one()
    response = await escalate(await as_user("student"), message_id=str(question.id))
    assert response.status_code == 404


async def test_an_answer_of_another_workspace_is_404(as_user, db_session):
    other_ws = await make_workspace(db_session)
    stranger = await make_active_user(db_session, other_ws)
    theirs = await add_answer(db_session, other_ws, stranger)
    response = await escalate(await as_user("student"), message_id=str(theirs.id))
    assert response.status_code == 404


async def test_the_same_answer_is_escalated_only_once(as_user, db_session, ws, people):
    answer = await add_answer(db_session, ws, people["student"])
    client = await as_user("student")
    assert (await escalate(client, message_id=str(answer.id))).status_code == 201
    again = await escalate(client, message_id=str(answer.id))
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_escalated"


async def test_escalations_per_day_are_limited(as_user, settings):
    client = await as_user("student")
    for i in range(settings.ESCALATIONS_PER_DAY):
        assert (await escalate(client, question=f"Question {i}?")).status_code == 201
    response = await escalate(client, question="One more?")
    assert response.status_code == 429
    assert "Retry-After" in response.headers


# --- staff queue --------------------------------------------------------------------------


async def make_escalation(session, ws, user, question="When is the DBMS exam?", **kw):
    e = Escalation(workspace_id=ws.id, user_id=user.id, question=question, **kw)
    session.add(e)
    await session.flush()
    return e


async def test_queue_is_oldest_first_and_filtered_by_status(as_user, db_session, ws, people):
    now = utcnow()
    new = await make_escalation(db_session, ws, people["student"], "new", created_at=now)
    old = await make_escalation(
        db_session, ws, people["other"], "old", created_at=now - dt.timedelta(hours=3)
    )
    taken = await make_escalation(
        db_session,
        ws,
        people["student"],
        "taken",
        status="in_progress",
        created_at=now - dt.timedelta(hours=1),
    )
    client = await as_user("staff")
    everything = (await client.get("/escalations")).json()
    assert [e["question"] for e in everything] == ["old", "taken", "new"]
    assert all(e["asked_by_email"] is None for e in everything)  # 9C P9: nobody took them
    open_only = (await client.get("/escalations", params={"status": "open"})).json()
    assert [e["id"] for e in open_only] == [str(old.id), str(new.id)]
    in_progress = (await client.get("/escalations", params={"status": "in_progress"})).json()
    assert [e["id"] for e in in_progress] == [str(taken.id)]
    bad = await client.get("/escalations", params={"status": "closed"})
    assert bad.status_code == 422


async def test_queue_shows_only_this_workspace(as_user, db_session):
    other_ws = await make_workspace(db_session)
    await make_escalation(db_session, other_ws, await make_active_user(db_session, other_ws))
    assert (await (await as_user("staff")).get("/escalations")).json() == []


async def test_staff_take_an_escalation(as_user, db_session, ws, people):
    e = await make_escalation(db_session, ws, people["student"])
    client = await as_user("staff")
    response = await client.post(f"/escalations/{e.id}/take", headers=csrf(client))
    assert response.status_code == 200
    assert response.json()["status"] == "in_progress"
    assert response.json()["taken_by_email"] == "coord@college.edu"


async def test_staff_answer_emails_the_student_and_tracks_response_time(
    as_user, db_session, ws, people, outbox
):
    e = await make_escalation(
        db_session,
        ws,
        people["student"],
        "Can I change my elective?",
        sources_tried=TRIED,
        created_at=utcnow() - dt.timedelta(hours=2),
    )
    client = await as_user("staff")
    response = await client.post(
        f"/escalations/{e.id}/answer",
        json={"answer": "Yes, until 20 July, at the department office."},
        headers=csrf(client),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "answered"
    assert body["answered_by_email"] == body["taken_by_email"] == "coord@college.edu"
    assert 7190 <= body["response_seconds"] <= 7300
    assert body["email_sent_at"] is not None
    assert body["sources_tried"][0]["title"] == "Exam timetable"

    [mail] = outbox
    assert mail.to == "ravi@college.edu"
    assert "Can I change my elective?" in mail.text
    assert "Yes, until 20 July" in mail.text
    assert "/my-escalations" not in mail.text  # that page is gone (D101)


async def test_answering_twice_is_409_and_sends_one_email(as_user, db_session, ws, people, outbox):
    e = await make_escalation(db_session, ws, people["student"])
    client = await as_user("staff")
    url = f"/escalations/{e.id}/answer"
    assert (await client.post(url, json={"answer": "A"}, headers=csrf(client))).status_code == 200
    again = await client.post(url, json={"answer": "B"}, headers=csrf(client))
    assert again.status_code == 409
    take = await client.post(f"/escalations/{e.id}/take", headers=csrf(client))
    assert take.status_code == 409
    assert len(outbox) == 1
    await db_session.refresh(e)
    assert e.answer == "A"


async def test_an_empty_answer_is_422(as_user, db_session, ws, people, outbox):
    e = await make_escalation(db_session, ws, people["student"])
    client = await as_user("staff")
    response = await client.post(
        f"/escalations/{e.id}/answer", json={"answer": "  "}, headers=csrf(client)
    )
    assert response.status_code == 422
    assert outbox == []


async def test_the_answer_is_saved_when_the_email_cant_be_queued(
    app, as_user, db_session, ws, people
):
    class BrokenMailer:
        async def send(self, message, **kw):
            raise ConnectionError("redis down")

    app.state.mailer = BrokenMailer()
    e = await make_escalation(db_session, ws, people["student"])
    client = await as_user("staff")
    response = await client.post(
        f"/escalations/{e.id}/answer", json={"answer": "Yes."}, headers=csrf(client)
    )
    assert response.status_code == 200
    assert response.json()["status"] == "answered"
    assert response.json()["email_sent_at"] is None


async def test_staff_of_another_workspace_get_404(make_client, db_session, settings, ws, people):
    e = await make_escalation(db_session, ws, people["student"])
    other_ws = await make_workspace(db_session)
    stranger = await make_active_user(db_session, other_ws, role="staff")
    client = await log_in(make_client(), db_session, settings, stranger)
    assert (await client.get(f"/escalations/{e.id}")).status_code == 404
    response = await client.post(
        f"/escalations/{e.id}/answer", json={"answer": "x"}, headers=csrf(client)
    )
    assert response.status_code == 404


# --- what students see --------------------------------------------------------------------


async def test_students_see_their_own_escalations_and_replies(as_user, db_session, ws, people):
    mine = await make_escalation(
        db_session, ws, people["student"], status="answered", answer="Monday.", answered_at=utcnow()
    )
    await make_escalation(db_session, ws, people["other"], "Sita's question")
    listed = (await (await as_user("student")).get("/me/escalations")).json()
    assert [e["id"] for e in listed] == [str(mine.id)]
    assert listed[0]["answer"] == "Monday."
    assert "answered_by_email" not in listed[0]


async def test_a_student_cant_read_another_students_escalation(as_user, db_session, ws, people):
    theirs = await make_escalation(db_session, ws, people["other"], "Sita's question")
    client = await as_user("student")
    other = await client.get(f"/escalations/{theirs.id}")
    missing = await client.get(f"/escalations/{uuid.uuid4()}")
    assert other.status_code == missing.status_code == 404
    assert "Sita" not in other.text


async def test_a_student_reads_their_own_escalation_without_staff_details(
    as_user, db_session, ws, people
):
    mine = await make_escalation(db_session, ws, people["student"], sources_tried=TRIED)
    body = (await (await as_user("student")).get(f"/escalations/{mine.id}")).json()
    assert body["id"] == str(mine.id)
    assert "sources_tried" not in body and "asked_by_email" not in body


async def test_staff_read_any_escalation_with_details(as_user, db_session, ws, people):
    e = await make_escalation(db_session, ws, people["student"], sources_tried=TRIED)
    body = (await (await as_user("staff")).get(f"/escalations/{e.id}")).json()
    assert body["asked_by_email"] is None  # 9C P9: not taken yet
    assert body["sources_tried"][0]["title"] == "Exam timetable"


async def test_only_the_staff_member_who_took_it_sees_the_students_email(
    as_user, db_session, ws, people
):
    # 9C P9: staff saw every student's email on every escalation.
    e = await make_escalation(db_session, ws, people["student"])
    taker = await as_user("staff")
    took = await taker.post(f"/escalations/{e.id}/take", headers=csrf(taker))
    assert took.json()["asked_by_email"] == "ravi@college.edu"
    assert (await taker.get(f"/escalations/{e.id}")).json()["asked_by_email"] == "ravi@college.edu"
    queue = (await taker.get("/escalations")).json()
    assert [x["asked_by_email"] for x in queue if x["id"] == str(e.id)] == ["ravi@college.edu"]
    other = await as_user("admin")
    assert (await other.get(f"/escalations/{e.id}")).json()["asked_by_email"] is None
    assert "ravi@college.edu" not in (await other.get("/escalations")).text


async def test_members_cant_take_or_answer(as_user, db_session, ws, people):
    e = await make_escalation(db_session, ws, people["student"])
    client = await as_user("student")
    take = await client.post(f"/escalations/{e.id}/take", headers=csrf(client))
    answer = await client.post(
        f"/escalations/{e.id}/answer", json={"answer": "self"}, headers=csrf(client)
    )
    assert take.status_code == answer.status_code == 403


# --- 9C C9 + TR9: the reply email is retried; "emailed" only when really sent -------------


class QueueingMailer:
    """Like Celery: queues and returns False (the task records the send later)."""

    def __init__(self):
        self.queued = []

    async def send(self, message, *, escalation_id=None):
        self.queued.append((message.to, escalation_id))
        return False


async def test_a_queued_email_is_not_reported_as_sent(app, as_user, db_session, ws, people):
    app.state.mailer = QueueingMailer()
    e = await make_escalation(db_session, ws, people["student"])
    client = await as_user("staff")
    body = (
        await client.post(
            f"/escalations/{e.id}/answer", json={"answer": "Yes."}, headers=csrf(client)
        )
    ).json()
    assert body["email_sent_at"] is None  # queued only
    assert app.state.mailer.queued == [("ravi@college.edu", str(e.id))]


async def test_the_hourly_job_retries_unsent_reply_emails(db_session, settings, redis, ws, people):
    from app.providers.fakes import FakeEmailSender
    from app.services.escalation_mail import retry_unsent

    now = utcnow()
    old = await make_escalation(
        db_session, ws, people["student"], status="answered", answer="Yes.",
        answered_at=now - dt.timedelta(hours=2),
    )  # fmt: skip
    fresh = await make_escalation(
        db_session, ws, people["student"], "fresh?", status="answered", answer="Yes.",
        answered_at=now - dt.timedelta(minutes=5),
    )  # fmt: skip
    done = await make_escalation(
        db_session, ws, people["student"], "done?", status="answered", answer="Yes.",
        answered_at=now - dt.timedelta(hours=2), email_sent_at=now,
    )  # fmt: skip
    mailer = FakeEmailSender()
    assert await retry_unsent(db_session, settings, mailer=mailer, redis=redis, now=now) == 1
    assert [m.to for m in mailer.outbox] == ["ravi@college.edu"]
    await db_session.refresh(old)
    assert old.email_sent_at is not None
    assert fresh.email_sent_at is None and done.email_sent_at == now
    assert await retry_unsent(db_session, settings, mailer=mailer, redis=redis, now=now) == 0


async def test_the_retry_gives_up_after_three_tries(db_session, settings, redis, ws, people):
    from app.services.escalation_mail import retry_unsent

    await make_escalation(
        db_session, ws, people["student"], status="answered", answer="Yes.",
        answered_at=utcnow() - dt.timedelta(hours=2),
    )  # fmt: skip
    mailer = QueueingMailer()
    for _ in range(5):
        await retry_unsent(db_session, settings, mailer=mailer, redis=redis)
    assert len(mailer.queued) == 3


def test_the_email_task_records_the_send_for_an_escalation(monkeypatch):
    import uuid as _uuid

    from app.tasks import email as email_task

    marked = []

    async def fake_mark(escalation_id):
        marked.append(escalation_id)

    monkeypatch.setattr(email_task, "mark_escalation_emailed", fake_mark)
    from app.providers.fakes import FakeEmailSender

    monkeypatch.setattr(email_task, "get_email_sender", lambda s: FakeEmailSender())
    eid = str(_uuid.uuid4())
    email_task.send_email.apply(args=("a@b.edu", "Hi", "Text", eid)).get()
    assert marked == [_uuid.UUID(eid)]
    email_task.send_email.apply(args=("a@b.edu", "Hi", "Text")).get()
    assert len(marked) == 1


def test_the_retry_runs_every_hour():
    from app.worker import celery_app

    assert celery_app.conf.beat_schedule["escalation-emails"]["task"] == "escalations.retry_emails"


# --- 9C2 TR5, TR10 -----------------------------------------------------------------------------


async def test_take_does_not_steal_a_colleagues_escalation(as_user, db_session, ws, people):
    e = await make_escalation(db_session, ws, people["student"])
    first, second = await as_user("staff"), await as_user("admin")
    assert (await first.post(f"/escalations/{e.id}/take", headers=csrf(first))).status_code == 200
    stolen = await second.post(f"/escalations/{e.id}/take", headers=csrf(second))
    assert (stolen.status_code, stolen.json()["error"]["code"]) == (409, "already_taken")
    again = await first.post(f"/escalations/{e.id}/take", headers=csrf(first))
    assert again.status_code == 200  # taking your own again is fine


async def test_a_duplicate_escalation_does_not_use_the_daily_quota(
    app, as_user, db_session, ws, people
):
    app.state.settings.ESCALATIONS_PER_DAY = 2
    client = await as_user("student")
    answer = await add_answer(db_session, ws, people["student"])
    assert (await escalate(client, message_id=str(answer.id))).status_code == 201
    for _ in range(3):  # the same answer again: refused, but not counted
        assert (await escalate(client, message_id=str(answer.id))).status_code == 409
    other = await add_answer(db_session, ws, people["student"], "Another question?")
    assert (await escalate(client, message_id=str(other.id))).status_code == 201
