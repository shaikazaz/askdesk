"""Real two-connection concurrency (9C2 QA7, SE2): the other tests run in one rolled-back
transaction, so they can't show what two requests at the same moment do. These tests commit
for real in their own workspace and delete it again at the end."""

import asyncio
import uuid

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, Document, SearchTerm, Workspace
from app.services.rag.query.vocabulary import refresh_vocabulary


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
    from app.services.rag.query.vocabulary import vocabulary_lock_key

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


async def test_questions_at_the_same_moment_keep_their_own_answers(
    db_engine, committed_workspace, settings
):
    """D91: six people ask at once and the first question gets its answer last. Every saved
    answer stands in the conversation of its own question."""
    from app.models import Conversation, Message
    from app.providers.chain import LLMChain
    from app.providers.fakes import FakeEmbedder, FakeLLM
    from app.services.authentication.permissions import Viewer
    from app.services.rag.generation.answer import AskContext, answer_events
    from app.services.rag.query.rewrite import Turn
    from tests.auth_helpers import make_active_user

    words = ["convocation", "ceremony", "attendance", "examination", "certificate", "library"]
    lines = "\n".join(f"The {w} office is in room {i + 201}." for i, w in enumerate(words))
    async with AsyncSession(db_engine) as s:
        doc = await s.scalar(select(Document).where(Document.workspace_id == committed_workspace))
        s.add(
            Chunk(
                workspace_id=committed_workspace,
                document_id=doc.id,
                chunk_index=1,
                content=lines,
                embed_text=lines,
                embedding=FakeEmbedder().vector(lines),
                token_count=60,
            )
        )
        await s.commit()

    class Slow(FakeLLM):
        """Answers the question of its own prompt, the first one asked last."""

        async def stream(self, messages, **options):
            text = messages[-1]["content"]
            at = next(i for i, w in enumerate(words) if f"Where is the {w} office" in text)
            await asyncio.sleep(0.05 * (len(words) - at))
            for piece in (f"The {words[at]} office ", f"is in room {at + 201} [S1]."):
                await asyncio.sleep(0.01)  # the streams overlap
                yield piece

        async def complete(self, messages, **options):  # the rewrite of a follow-up
            text = messages[-1]["content"]
            at = next(i for i, w in enumerate(words) if f"Where is the {w} office?\n" in text)
            result = await super().complete(messages, **options)
            return result.__class__(
                **result.__dict__ | {"text": f"Where is the {words[at - 1]} office?"}
            )

    settings = settings.model_copy(
        update={"SEARCH_MIN_SIMILARITY": 0.0, "SEARCH_MIN_SIMILARITY_ANY": 0.0}
    )
    chain = LLMChain([Slow(provider="ollama")], retries=0, backoff_seconds=0)
    order = []

    async def one(at: int) -> tuple[int, str]:
        async with AsyncSession(db_engine, expire_on_commit=False) as s:
            ws = await s.get(Workspace, committed_workspace)
            user = await make_active_user(s, ws, email=f"{words[at]}-{uuid.uuid4().hex[:6]}@c.edu")
            chat = Conversation(workspace_id=ws.id, user_id=user.id, title=words[at])
            s.add(chat)
            await s.flush()
            question = Message(
                workspace_id=ws.id,
                conversation_id=chat.id,
                role="user",
                content=f"Where is the {words[at]} office?",
            )
            s.add(question)
            await s.flush()
            before = f"Where is the {words[at - 1]} office?"
            ctx = AskContext(
                session=s,
                settings=settings,
                chain=chain,
                embedder=FakeEmbedder(),
                viewer=Viewer(ws.id, "member"),
                workspace=ws,
                conversation=chat,
                user_message=question,
                history=[Turn("user", before), Turn("assistant", "In room 1 [S1].")],
            )
            events = [e async for e in answer_events(ctx)]
            order.append(at)
            await s.commit()
            return chat.id, events[-1].data["content"]

    shown = await asyncio.gather(*(one(i) for i in range(len(words))))
    assert order[-1] == 0 and order != sorted(order)  # they really came back in another order
    async with AsyncSession(db_engine) as s:
        for at, (chat_id, content) in enumerate(shown):
            expected = f"The {words[at]} office is in room {at + 201} ["
            rows = (
                await s.scalars(
                    select(Message)
                    .where(Message.conversation_id == chat_id)
                    .order_by(Message.created_at)
                )
            ).all()
            assert content.startswith(expected)
            assert {m.role: m.content for m in rows}["assistant"] == content
            assert len(rows) == 2
