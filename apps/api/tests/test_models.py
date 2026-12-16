"""Database rules that protect the SPEC even if app code has a bug."""

import datetime as dt
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.models import Chunk, User, VerifiedAnswer, Workspace
from tests.factories import make_document, make_user, make_workspace


async def expect_integrity_error(session) -> None:
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


# --- rollback isolation: both tests insert the same unique slug --------------------------


@pytest.mark.parametrize("attempt", [1, 2])
async def test_each_test_starts_with_a_clean_database(db_session, attempt):
    existing = await db_session.scalar(select(Workspace).where(Workspace.slug == "isolation"))
    assert existing is None
    await make_workspace(db_session, slug="isolation")
    await db_session.commit()  # even a commit inside a test is rolled back afterwards


# --- search columns --------------------------------------------------------------------


def _unit(index: int) -> list[float]:
    vec = [0.0] * 1024
    vec[index] = 1.0
    return vec


async def test_tsv_is_filled_by_postgres_and_searchable(db_session):
    ws = await make_workspace(db_session)
    doc = await make_document(db_session, ws)
    db_session.add(
        Chunk(
            workspace_id=ws.id,
            document_id=doc.id,
            chunk_index=0,
            content="The DBMS lab exam is on Monday.",
            embed_text="Exam timetable · 2026-01-10 · Labs\nThe DBMS lab exam is on Monday.",
            token_count=12,
        )
    )
    await db_session.flush()
    hits = await db_session.scalars(
        select(Chunk.chunk_index).where(
            Chunk.tsv.op("@@")(text("websearch_to_tsquery('english', 'dbms exams')"))
        )
    )
    assert hits.all() == [0]


async def test_vector_cosine_search_returns_nearest_first(db_session):
    ws = await make_workspace(db_session)
    doc = await make_document(db_session, ws)
    for i in range(3):
        db_session.add(
            Chunk(
                workspace_id=ws.id,
                document_id=doc.id,
                chunk_index=i,
                content=f"chunk {i}",
                embed_text=f"chunk {i}",
                token_count=2,
                embedding=_unit(i),
            )
        )
    await db_session.flush()
    # Exact scan: this test checks cosine ordering, not the HNSW index. Rolled-back chunks of
    # earlier tests (many with this very vector) stay in the index until VACUUM and can hide
    # the live row from an index scan (see test_search_dead_rows.py).
    await db_session.execute(text("SET LOCAL enable_indexscan = off"))
    nearest = await db_session.scalars(
        select(Chunk.chunk_index).order_by(Chunk.embedding.cosine_distance(_unit(2))).limit(1)
    )
    assert nearest.one() == 2


async def test_wrong_embedding_size_is_rejected(db_session):
    from sqlalchemy.exc import DBAPIError, StatementError

    ws = await make_workspace(db_session)
    doc = await make_document(db_session, ws)
    db_session.add(
        Chunk(
            workspace_id=ws.id,
            document_id=doc.id,
            chunk_index=0,
            content="x",
            embed_text="x",
            token_count=1,
            embedding=[1.0, 0.0, 0.0],
        )
    )
    with pytest.raises((DBAPIError, StatementError)):
        await db_session.flush()
    await db_session.rollback()


async def test_same_chunk_index_twice_is_rejected(db_session):
    ws = await make_workspace(db_session)
    doc = await make_document(db_session, ws)
    for _ in range(2):
        db_session.add(
            Chunk(
                workspace_id=ws.id,
                document_id=doc.id,
                chunk_index=0,
                content="x",
                embed_text="x",
                token_count=1,
            )
        )
    await expect_integrity_error(db_session)


# --- document rules --------------------------------------------------------------------


async def test_publish_without_doc_date_is_rejected(db_session):
    ws = await make_workspace(db_session)
    await make_document(db_session, ws, status="draft")
    doc = await make_document(db_session, ws, status="draft")
    doc.status = "published"
    await expect_integrity_error(db_session)


async def test_publish_with_doc_date_is_allowed(db_session):
    ws = await make_workspace(db_session)
    doc = await make_document(db_session, ws, status="published", doc_date=dt.date(2026, 1, 10))
    assert doc.status == "published"


async def test_only_one_published_version_per_group(db_session):
    ws = await make_workspace(db_session)
    group, day = uuid.uuid4(), dt.date(2026, 1, 10)
    await make_document(db_session, ws, version_group_id=group, status="published", doc_date=day)
    v2 = await make_document(
        db_session, ws, version_group_id=group, version=2, status="draft", doc_date=day
    )  # a draft v2 next to the published v1 is fine
    v2.status = "published"
    await expect_integrity_error(db_session)


async def test_duplicate_file_in_same_workspace_is_rejected(db_session):
    ws = await make_workspace(db_session)
    await make_document(db_session, ws, sha256="a" * 64)
    with pytest.raises(IntegrityError):
        await make_document(db_session, ws, sha256="a" * 64)
    await db_session.rollback()


async def test_same_file_in_another_workspace_is_allowed(db_session):
    ws1, ws2 = await make_workspace(db_session), await make_workspace(db_session)
    await make_document(db_session, ws1, sha256="b" * 64)
    await make_document(db_session, ws2, sha256="b" * 64)


async def test_unknown_document_status_is_rejected(db_session):
    ws = await make_workspace(db_session)
    with pytest.raises(IntegrityError):
        await make_document(db_session, ws, status="archived")
    await db_session.rollback()


# --- users and verified answers ----------------------------------------------------------


async def test_unknown_role_is_rejected(db_session):
    ws = await make_workspace(db_session)
    with pytest.raises(IntegrityError):
        await make_user(db_session, ws, role="superuser")
    await db_session.rollback()


async def test_email_must_be_lowercase(db_session):
    ws = await make_workspace(db_session)
    with pytest.raises(IntegrityError):
        await make_user(db_session, ws, email="Student@Example.edu")
    await db_session.rollback()


async def test_same_email_in_two_workspaces_is_allowed(db_session):
    ws1, ws2 = await make_workspace(db_session), await make_workspace(db_session)
    await make_user(db_session, ws1, email="a@x.edu")
    await make_user(db_session, ws2, email="a@x.edu")
    count = await db_session.scalar(
        select(text("count(*)")).select_from(User).where(User.email == "a@x.edu")
    )
    assert count == 2


async def test_new_user_is_inactive_member_by_default(db_session):
    ws = await make_workspace(db_session)
    user = await make_user(db_session, ws, email="new@x.edu", role="member")
    await db_session.refresh(user)
    assert user.is_active is False
    assert user.is_guest is False


async def test_self_approval_is_rejected_by_the_database(db_session):
    ws = await make_workspace(db_session)
    staff = await make_user(db_session, ws, role="staff")
    db_session.add(
        VerifiedAnswer(
            workspace_id=ws.id,
            question="When is the DBMS exam?",
            answer="Monday [S1]",
            proposed_by=staff.id,
            approved_by=staff.id,
            status="approved",
        )
    )
    await expect_integrity_error(db_session)


async def test_approval_by_another_staff_member_is_allowed(db_session):
    ws = await make_workspace(db_session)
    a = await make_user(db_session, ws, role="staff")
    b = await make_user(db_session, ws, role="staff")
    db_session.add(
        VerifiedAnswer(
            workspace_id=ws.id,
            question="q",
            answer="a",
            proposed_by=a.id,
            approved_by=b.id,
            status="approved",
        )
    )
    await db_session.flush()


async def test_bad_workspace_slug_is_rejected(db_session):
    with pytest.raises(IntegrityError):
        await make_workspace(db_session, slug="Bad Slug!")
    await db_session.rollback()
