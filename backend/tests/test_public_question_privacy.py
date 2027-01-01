# ruff: noqa: F811  (pytest fixtures imported from other test modules)
"""SPEC I4 (9C P2, P3): a verified answer's question is shown to other students, so personal
data in it is masked on propose and edit (and by migration 0012 for old rows); the audit log
stores only the question's length, never its text."""

import uuid

import pytest
from sqlalchemy import select, text

from app.models import AuditLog, VerifiedAnswer
from tests.conftest import run_upgrade
from tests.factories import make_document, make_workspace
from tests.search_helpers import DAY
from tests.test_migrations import empty_db_engine  # noqa: F401
from tests.test_verified_answers import as_user, people, post, propose  # noqa: F401

RAW = "AP2211003 here, phone 9876543210: when are hall tickets issued?"
MASKED = "AP*****03 here, phone 98******10: when are hall tickets issued?"


@pytest.fixture
async def ws(db_session):
    return await make_workspace(
        db_session, email_domain="college.edu", settings={"roll_number_pattern": r"AP\d{7}"}
    )


@pytest.fixture
async def docs(db_session, ws):
    return {
        "rules": await make_document(
            db_session, ws, title="Exam rules", status="published", doc_date=DAY
        )
    }


async def test_propose_masks_the_question_and_audits_only_its_length(as_user, db_session, ws, docs):
    response = await propose(await as_user("a"), docs, question=RAW)
    assert response.status_code == 201, response.text
    assert response.json()["question"] == MASKED
    saved = await db_session.get(VerifiedAnswer, uuid.UUID(response.json()["id"]))
    assert saved.question == MASKED
    (details,) = (
        await db_session.execute(select(AuditLog.details).where(AuditLog.workspace_id == ws.id))
    ).scalars()
    assert "question" not in details and details["question_len"] == len(MASKED)
    assert "9876543210" not in str(details)


async def test_edit_masks_the_question_too(as_user, db_session, ws, docs):
    first = (await propose(await as_user("a"), docs)).json()
    response = await post(
        await as_user("b"),
        f"/verified-answers/{first['id']}/revisions",
        {"question": RAW, "answer": "3 days before.", "document_ids": [str(docs["rules"].id)]},
    )
    assert response.status_code == 201, response.text
    assert response.json()["question"] == MASKED


async def test_a_question_without_personal_data_is_unchanged(as_user, docs):
    response = await propose(await as_user("a"), docs, question="When is the DBMS exam 2026?")
    assert response.json()["question"] == "When is the DBMS exam 2026?"


async def test_migration_0012_masks_old_questions_and_audit_rows(empty_db_engine):
    async with empty_db_engine.begin() as conn:
        await conn.run_sync(run_upgrade, "0011")
        await conn.execute(
            text(
                "INSERT INTO workspaces (id, slug, name, settings) VALUES "
                "('00000000-0000-0000-0000-0000000000aa', 'm12', 'M12', "
                '\'{"roll_number_pattern": "AP\\\\d{7}"}\')'
            )
        )
        await conn.execute(
            text(
                "INSERT INTO verified_answers (id, workspace_id, group_id, question, answer) "
                "VALUES ('00000000-0000-0000-0000-0000000000cc', "
                "'00000000-0000-0000-0000-0000000000aa', "
                "'00000000-0000-0000-0000-0000000000cc', :q, 'x')"
            ),
            {"q": RAW},
        )
        await conn.execute(
            text(
                "INSERT INTO audit_logs (workspace_id, action, target_type, details) VALUES "
                "('00000000-0000-0000-0000-0000000000aa', 'propose', 'verified_answer', "
                "jsonb_build_object('question', CAST(:q AS text), 'revision', 1))"
            ),
            {"q": RAW},
        )
        await conn.run_sync(run_upgrade, "0012")
        question = await conn.scalar(text("SELECT question FROM verified_answers"))
        details = await conn.scalar(text("SELECT details FROM audit_logs"))
    assert question == MASKED
    assert details == {"question_len": len(RAW), "revision": 1}
