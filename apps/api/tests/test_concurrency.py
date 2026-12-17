"""Real two-connection concurrency (9C2 QA7, SE2): the other tests run in one rolled-back
transaction, so they can't show what two requests at the same moment do. These tests commit
for real in their own workspace and delete it again at the end."""

import asyncio
import uuid

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, Document, SearchTerm, Workspace
from app.services.vocabulary import refresh_vocabulary


@pytest.fixture
async def committed_workspace(db_engine):
    ws_id = uuid.uuid4()
    async with AsyncSession(db_engine, expire_on_commit=False) as s:
        ws = Workspace(id=ws_id, slug=f"cc-{ws_id.hex[:8]}", name="Concurrency")
        s.add(ws)
        await s.flush()
        doc = Document(
            workspace_id=ws_id,
            version_group_id=uuid.uuid4(),
            title="Rules",
            original_filename="r.pdf",
            storage_key=uuid.uuid4().hex,
            mime_type="application/pdf",
            size_bytes=1,
            sha256=uuid.uuid4().hex * 2,
            status="published",
            doc_date=__import__("datetime").date(2026, 1, 1),
        )
        s.add(doc)
        await s.flush()
        s.add(
            Chunk(
                workspace_id=ws_id,
                document_id=doc.id,
                chunk_index=0,
                content="convocation ceremony attendance examination",
                embed_text="convocation ceremony attendance examination",
                token_count=4,
            )
        )
        await s.commit()
    yield ws_id
    async with AsyncSession(db_engine) as s:
        await s.execute(delete(Workspace).where(Workspace.id == ws_id))
        await s.commit()


async def test_two_vocabulary_rebuilds_at_once_do_not_collide(db_engine, committed_workspace):
    # SE2: both used to delete and then insert the same words -> unique violation -> 500
    async def rebuild(pause: float):
        async with AsyncSession(db_engine) as s:
            await refresh_vocabulary(s, committed_workspace)
            await asyncio.sleep(pause)  # hold the transaction open while the other starts
            await s.commit()

    await asyncio.gather(rebuild(0.3), rebuild(0.0))
    async with AsyncSession(db_engine) as s:
        count = await s.scalar(
            select(func.count())
            .select_from(SearchTerm)
            .where(SearchTerm.workspace_id == committed_workspace)
        )
    assert count == 4  # each word once


async def test_the_advisory_lock_serialises_two_connections(db_engine, committed_workspace):
    from app.services.vocabulary import vocabulary_lock_key

    key = vocabulary_lock_key(committed_workspace)
    async with db_engine.connect() as a, db_engine.connect() as b:
        await a.begin()
        await a.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})
        await b.begin()
        got = await b.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key})
        assert got is False  # held by the other transaction
        await a.commit()
        got = await b.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key})
        assert got is True
        await b.commit()
