"""HNSW and dead rows: deleted or rolled-back chunks stay in the index until VACUUM.

A plain index scan takes its ef_search best candidates and only then drops the invisible
ones, so it can return a wrong chunk or none. hybrid_search uses pgvector's iterative scan,
which keeps searching until it has enough visible rows. (Found 2026-12-16: two older tests
that used plain scans became flaky once the test run left many rolled-back chunks.)
"""

from app.models import Chunk
from app.services.authentication.permissions import Viewer
from app.services.rag.retrieval.search import hybrid_search
from tests.factories import make_workspace
from tests.search_helpers import EMBEDDER, make_doc_with_chunks

TARGET = "The library opens at 8 am on working days."
QUESTION = "When does the library open?"


async def leave_dead_rows(session, ws, n=400):
    """Chunks close to the question, inserted and rolled back: dead entries in the index."""
    doc = await make_doc_with_chunks(session, ws, [], title="Noise")
    savepoint = await session.begin_nested()
    vector = EMBEDDER.vector(QUESTION)
    for i in range(n):
        session.add(
            Chunk(workspace_id=ws.id, document_id=doc.id, chunk_index=i, content=f"noise {i}",
                  embed_text=f"noise {i}", token_count=2, embedding=vector)
        )  # fmt: skip
    await session.flush()
    await savepoint.rollback()


async def test_hybrid_search_finds_the_live_chunk_among_many_dead_ones(db_session, settings):
    ws = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, ws, [TARGET], title="Library guide")
    await leave_dead_rows(db_session, ws)
    viewer = Viewer(workspace_id=ws.id, role="member")
    result = await hybrid_search(
        db_session, viewer, QUESTION, EMBEDDER.vector(QUESTION), settings=settings
    )
    assert result.vector_count == 1
    assert result.hits[0].chunk.content == TARGET


async def test_large_workspaces_use_the_index_small_ones_an_exact_scan(db_session, settings):
    # 9C2 SE4: the switch between the two (the EXPLAIN test in test_search shows the index
    # can be used at all)
    ws = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, ws, [TARGET], title="Library guide")
    viewer = Viewer(workspace_id=ws.id, role="member")
    for exact_below in (0, 10):  # 0: always the index path; 10: this workspace is small
        s = settings.model_copy(update={"VECTOR_EXACT_BELOW": exact_below})
        result = await hybrid_search(
            db_session, viewer, QUESTION, EMBEDDER.vector(QUESTION), settings=s
        )
        assert result.hits[0].chunk.content == TARGET
