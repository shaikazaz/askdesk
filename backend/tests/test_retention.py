"""SPEC I4: retention jobs with a fixed "now" (frozen time): just inside the limit stays,
just outside goes; other workspaces, documents, verified answers and real users stay; a
second run deletes nothing; a dry run deletes nothing and counts the same."""

import datetime as dt

import pytest
from sqlalchemy import func, select, update

from app.core.security import utcnow
from app.models import (
    AuditLog,
    Chunk,
    Conversation,
    Document,
    EmailToken,
    Escalation,
    Feedback,
    GlossaryTerm,
    Message,
    RefreshToken,
    ReviewBatch,
    User,
    UserSession,
    VerifiedAnswer,
)
from app.retention import format_counts
from app.retention import main as retention_cli
from app.services import retention
from app.worker import celery_app
from tests.auth_helpers import make_active_user, make_guest
from tests.factories import make_answer, make_workspace
from tests.search_helpers import make_doc_with_chunks

NOW = utcnow().replace(microsecond=0)
DAY = dt.timedelta(days=1)
MIN = dt.timedelta(minutes=1)


async def count(session, model, *where) -> int:
    return int(await session.scalar(select(func.count()).select_from(model).where(*where)))


async def old_answer(session, ws, user, when: dt.datetime, *, feedback: bool = True) -> Message:
    answer = await make_answer(session, ws, user, created_at=when)
    await session.execute(
        update(Conversation)
        .where(Conversation.id == answer.conversation_id)
        .values(created_at=when - MIN, updated_at=when)
    )
    if feedback:
        session.add(
            Feedback(
                workspace_id=ws.id,
                message_id=answer.id,
                user_id=user.id,
                rating="up",
                created_at=when,
                updated_at=when,
            )
        )
    await session.flush()
    return answer


@pytest.fixture
async def world(db_session, settings):
    ws = await make_workspace(db_session, slug="keep-a", email_domain="a.edu")
    other = await make_workspace(db_session, slug="keep-b", email_domain="b.edu")
    member = await make_active_user(db_session, ws)
    limit = NOW - settings.RETENTION_DAYS * DAY
    w = {"ws": ws, "other": other, "member": member, "limit": limit}
    w["inside"] = await old_answer(db_session, ws, member, limit + MIN)
    w["outside"] = await old_answer(db_session, ws, member, limit - MIN)
    other_user = await make_active_user(db_session, other)
    w["other_recent"] = await old_answer(db_session, other, other_user, NOW - 10 * DAY)
    return w


async def test_messages_just_inside_stay_and_just_outside_go(db_session, settings, world):
    out = await retention.daily(db_session, settings, NOW)
    inside, outside = world["inside"], world["outside"]
    assert await count(db_session, Message, Message.id == inside.id) == 1
    assert await count(db_session, Message, Message.id == outside.id) == 0
    # the question before it (2 s older) and its conversation and feedback are gone too
    assert await count(db_session, Message, Message.conversation_id == outside.conversation_id) == 0
    assert await count(db_session, Conversation, Conversation.id == outside.conversation_id) == 0
    assert await count(db_session, Feedback, Feedback.message_id == outside.id) == 0
    assert await count(db_session, Feedback, Feedback.message_id == inside.id) == 1
    a = next(c for c in out if c.slug == "keep-a")
    assert a.rows["messages"] == 2 and a.rows["conversations"] == 1 and a.rows["feedback"] == 1


async def test_other_workspaces_are_untouched(db_session, settings, world):
    out = await retention.daily(db_session, settings, NOW)
    b = next(c for c in out if c.slug == "keep-b")
    assert b.total == 0
    recent = world["other_recent"]
    assert await count(db_session, Message, Message.id == recent.id) == 1


async def test_a_second_run_deletes_nothing(db_session, settings, world):
    first = await retention.daily(db_session, settings, NOW)
    assert sum(c.total for c in first) > 0
    second = await retention.daily(db_session, settings, NOW)
    assert sum(c.total for c in second) == 0


async def test_dry_run_counts_the_same_and_deletes_nothing(db_session, settings, world):
    dry = await retention.daily(db_session, settings, NOW, dry_run=True)
    assert await count(db_session, Message, Message.id == world["outside"].id) == 1
    assert await count(db_session, AuditLog, AuditLog.action == "retention_run") == 0
    real = await retention.daily(db_session, settings, NOW)
    assert [c.rows for c in dry] == [c.rows for c in real]


async def test_one_audit_row_per_workspace_with_counts_only(db_session, settings, world):
    await retention.daily(db_session, settings, NOW)
    rows = (
        await db_session.scalars(
            select(AuditLog).where(
                AuditLog.action == "retention_run", AuditLog.workspace_id == world["ws"].id
            )
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].actor_user_id is None
    assert rows[0].details["deleted"]["messages"] == 2
    assert rows[0].details["job"] == "daily"
    assert "@" not in str(rows[0].details)  # counts only, no personal data


async def test_escalations_go_180_days_after_they_were_answered(db_session, settings, world):
    ws, member, limit = world["ws"], world["member"], world["limit"]
    answered_old = Escalation(
        workspace_id=ws.id,
        user_id=member.id,
        question="Old?",
        status="answered",
        answer="Yes.",
        answered_at=limit - MIN,
    )
    answered_inside = Escalation(
        workspace_id=ws.id,
        user_id=member.id,
        question="Newer?",
        status="answered",
        answer="Yes.",
        answered_at=limit + MIN,
    )
    open_old = Escalation(
        workspace_id=ws.id, user_id=member.id, question="Still open?", created_at=limit - 9 * DAY
    )
    db_session.add_all([answered_old, answered_inside, open_old])
    await db_session.flush()
    await retention.daily(db_session, settings, NOW)
    assert await count(db_session, Escalation, Escalation.id == answered_old.id) == 0
    assert await count(db_session, Escalation, Escalation.id == answered_inside.id) == 1
    assert await count(db_session, Escalation, Escalation.id == open_old.id) == 1  # in the queue


async def test_open_escalations_untouched_for_twice_the_period_go(db_session, settings, world):
    # 9C P7: the privacy page says 180 days; an open question nobody touched for 360 days goes.
    ws, member = world["ws"], world["member"]
    stale = NOW - dt.timedelta(days=2 * settings.RETENTION_DAYS)
    never_taken = Escalation(
        workspace_id=ws.id, user_id=member.id, question="Forgotten?", created_at=stale - MIN
    )
    taken_late = Escalation(
        workspace_id=ws.id,
        user_id=member.id,
        question="Taken recently?",
        status="in_progress",
        created_at=stale - DAY,
        taken_at=stale + MIN,
    )
    just_inside = Escalation(
        workspace_id=ws.id, user_id=member.id, question="Still fresh?", created_at=stale + MIN
    )
    db_session.add_all([never_taken, taken_late, just_inside])
    await db_session.flush()
    await retention.daily(db_session, settings, NOW)
    assert await count(db_session, Escalation, Escalation.id == never_taken.id) == 0
    assert await count(db_session, Escalation, Escalation.id == taken_late.id) == 1
    assert await count(db_session, Escalation, Escalation.id == just_inside.id) == 1


async def test_verified_answers_documents_glossary_and_reviews_survive(db_session, settings, world):
    ws, member, limit = world["ws"], world["member"], world["limit"]
    staff = await make_active_user(db_session, ws, role="staff")
    doc = await make_doc_with_chunks(db_session, ws, ["The DBMS exam is on Monday."])
    await db_session.execute(
        update(Document).where(Document.id == doc.id).values(created_at=limit - 99 * DAY)
    )
    escalation = Escalation(
        workspace_id=ws.id,
        user_id=member.id,
        message_id=world["outside"].id,
        question="DBMS exam?",
        status="answered",
        answer="Monday.",
        answered_at=limit - DAY,
    )
    db_session.add(escalation)
    await db_session.flush()
    verified = VerifiedAnswer(
        workspace_id=ws.id,
        question="DBMS exam?",
        answer="Monday.",
        escalation_id=escalation.id,
        proposed_by=staff.id,
        created_at=limit - 50 * DAY,
    )
    term = GlossaryTerm(workspace_id=ws.id, term="OD", term_key="od", expansion="on-duty")
    review = ReviewBatch(
        workspace_id=ws.id,
        days=7,
        items=[{"row": "R01", "message_id": str(world["outside"].id), "grade": "correct"}],
        created_at=limit - 9 * DAY,
    )
    db_session.add_all([verified, term, review])
    await db_session.flush()
    await retention.daily(db_session, settings, NOW)
    # the source conversation and the escalation are gone ...
    assert await count(db_session, Escalation, Escalation.id == escalation.id) == 0
    # ... but the verified answer, the document, its chunks, the glossary and the review stay
    assert await count(db_session, VerifiedAnswer, VerifiedAnswer.id == verified.id) == 1
    assert await count(db_session, Document, Document.id == doc.id) == 1
    assert await count(db_session, Chunk, Chunk.document_id == doc.id) == 1
    assert await count(db_session, GlossaryTerm, GlossaryTerm.id == term.id) == 1
    assert await count(db_session, ReviewBatch, ReviewBatch.id == review.id) == 1
    assert await count(db_session, User, User.id == member.id) == 1  # accounts are kept


async def test_sessions_tokens_and_audit_rows(db_session, settings, world):
    ws, member = world["ws"], world["member"]
    session_limit = NOW - settings.SESSION_RETENTION_DAYS * DAY
    token_limit = NOW - settings.TOKEN_RETENTION_DAYS * DAY
    audit_limit = NOW - settings.AUDIT_RETENTION_DAYS * DAY

    def device(**kw) -> UserSession:
        import uuid

        return UserSession(id=uuid.uuid4(), workspace_id=ws.id, user_id=member.id, **kw)

    ended_old = device(expires_at=NOW + DAY, revoked_at=session_limit - MIN)
    ended_inside = device(expires_at=NOW + DAY, revoked_at=session_limit + MIN)
    expired_old = device(expires_at=session_limit - MIN)
    active = device(expires_at=NOW + 5 * DAY)

    def token(**kw) -> EmailToken:
        import secrets

        return EmailToken(
            workspace_id=ws.id,
            user_id=member.id,
            purpose="reset_password",
            token_hash=secrets.token_hex(32),
            **kw,
        )

    used_old = token(expires_at=NOW + DAY, used_at=token_limit - MIN)
    expired_tok = token(expires_at=token_limit - MIN)
    fresh_tok = token(expires_at=NOW + DAY)

    def audit_row(when) -> AuditLog:
        return AuditLog(
            workspace_id=ws.id, action="publish", target_type="document", created_at=when
        )

    audit_old, audit_inside = audit_row(audit_limit - MIN), audit_row(audit_limit + MIN)
    refresh_old = RefreshToken(
        workspace_id=ws.id,
        user_id=member.id,
        family_id=ended_old.id,
        token_hash="r" * 64,
        expires_at=session_limit - MIN,
    )
    db_session.add_all([ended_old, ended_inside, expired_old, active, used_old, expired_tok])
    db_session.add_all([fresh_tok, audit_old, audit_inside, refresh_old])
    await db_session.flush()
    await retention.daily(db_session, settings, NOW)
    left = set(await db_session.scalars(select(UserSession.id)))
    assert left == {ended_inside.id, active.id}
    tokens = set(await db_session.scalars(select(EmailToken.id)))
    assert tokens == {fresh_tok.id}
    assert await count(db_session, AuditLog, AuditLog.id == audit_old.id) == 0
    assert await count(db_session, AuditLog, AuditLog.id == audit_inside.id) == 1
    assert await count(db_session, RefreshToken, RefreshToken.id == refresh_old.id) == 0


# --- hourly guest cleanup --------------------------------------------------------------


@pytest.fixture
async def demo(db_session, settings):
    return await make_workspace(db_session, slug=settings.DEMO_WORKSPACE_SLUG, is_demo=True)


async def test_guests_go_24_hours_after_their_session_ended(db_session, settings, demo):
    cutoff = retention.guest_cutoff(settings, NOW)
    old = await make_guest(db_session, demo)
    young = await make_guest(db_session, demo)
    await db_session.execute(update(User).where(User.id == old.id).values(created_at=cutoff - MIN))
    await db_session.execute(
        update(User).where(User.id == young.id).values(created_at=cutoff + MIN)
    )
    answer = await old_answer(db_session, demo, old, NOW - 2 * DAY)
    out = await retention.guests(db_session, settings, NOW)
    assert await count(db_session, User, User.id == old.id) == 0
    assert await count(db_session, User, User.id == young.id) == 1
    assert await count(db_session, Message, Message.conversation_id == answer.conversation_id) == 0
    assert await count(db_session, Feedback, Feedback.user_id == old.id) == 0
    d = next(c for c in out if c.slug == settings.DEMO_WORKSPACE_SLUG)
    assert d.rows == {"feedback": 1, "conversations": 1, "messages": 2, "guests": 1}
    second = await retention.guests(db_session, settings, NOW)
    assert sum(c.total for c in second) == 0
    assert (
        await count(
            db_session,
            AuditLog,
            AuditLog.action == "retention_run",
            AuditLog.workspace_id == demo.id,
        )
        == 1  # only the run that deleted something writes an audit row
    )


async def test_guest_cleanup_never_deletes_a_normal_user(db_session, settings, demo):
    ws = await make_workspace(db_session, slug="real-users", email_domain="real.edu")
    veteran = await make_active_user(db_session, ws)
    demo_member = await make_active_user(db_session, demo)  # a real account, even in demo
    long_ago = NOW - 900 * DAY
    for user in (veteran, demo_member):
        await db_session.execute(update(User).where(User.id == user.id).values(created_at=long_ago))
    await retention.guests(db_session, settings, NOW)
    assert await count(db_session, User, User.id.in_([veteran.id, demo_member.id])) == 2


# --- schedule and command line -----------------------------------------------------------


def test_beat_runs_the_jobs_daily_at_3_and_hourly_in_kolkata_time():
    schedule = celery_app.conf.beat_schedule
    daily = schedule["retention-daily"]
    assert daily["task"] == "retention.daily"
    assert daily["schedule"].hour == {3} and daily["schedule"].minute == {0}
    hourly = schedule["retention-guests"]["schedule"]
    assert hourly.minute == {15} and len(hourly.hour) == 24
    assert celery_app.conf.timezone == "Asia/Kolkata"


def test_cli_needs_dry_run_or_run(capsys):
    with pytest.raises(SystemExit):
        retention_cli([])
    with pytest.raises(SystemExit):
        retention_cli(["--dry-run", "--run"])


def test_cli_prints_counts_only():
    import uuid

    counts = [retention.Counts(uuid.uuid4(), "cse", {"messages": 4, "feedback": 1})]
    assert format_counts("Would delete:", counts) == [
        "Would delete:",
        "  cse: messages 4, feedback 1",
    ]


async def test_orphan_files_are_deleted_by_the_daily_job(db_session, tmp_path, world):
    # 9C P10: a failed file delete was only logged; the daily job now retries it.
    import os

    from app.services.documents.storage import DiskStorage
    from tests.factories import make_document

    storage = DiskStorage(tmp_path)
    doc = await make_document(db_session, world["ws"], status="draft")
    kept, orphan, fresh = doc.storage_key, "a" * 32, "b" * 32
    for key in (kept, orphan, fresh):
        storage.save(key, b"%PDF-1.4")
    temp = tmp_path / "aa" / ".upload-x1"
    temp.write_bytes(b"half")
    old = (NOW - 2 * dt.timedelta(hours=1)).timestamp()
    for key in (kept, orphan):
        os.utime(tmp_path / key[:2] / key, (old, old))
    os.utime(temp, (old, old))
    assert await retention.orphan_files(db_session, storage, NOW, dry_run=True) == 2
    assert storage.exists(orphan)  # a dry run deletes nothing
    assert await retention.orphan_files(db_session, storage, NOW) == 2
    assert storage.exists(kept)  # its document exists
    assert not storage.exists(orphan) and not temp.exists()
    assert storage.exists(fresh)  # younger than an hour: maybe an upload in progress
    assert await retention.orphan_files(db_session, storage, NOW) == 0


def test_stored_file_names_are_checked(tmp_path):
    import pytest

    from app.services.documents.storage import DiskStorage, StorageError

    storage = DiskStorage(tmp_path)
    for folder, name in (("..", "a" * 32), ("aa", "../../etc"), ("aa", ".upload-/../x")):
        with pytest.raises(StorageError):
            storage.delete_stored(folder, name)
