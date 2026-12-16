"""GET /search: hybrid search hits through the permission filter (SPEC D1, D2, B6)."""

import pytest

from app.providers.base import EmbeddingError
from tests.auth_helpers import log_in, make_active_user, make_guest
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

EXAM = "The DBMS end semester exam is on 12 November 2025 in hall B."


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [EXAM], title="Exam rules")
    await make_doc_with_chunks(
        db_session, workspace, ["Draft: DBMS viva on 20 November."], status="draft"
    )
    return workspace


async def login(client, session, settings, ws, role="member"):
    await log_in(client, session, settings, await make_active_user(session, ws, role=role))


async def test_search_returns_ranked_hits(db_client, db_session, settings, ws):
    await login(db_client, db_session, settings, ws)
    response = await db_client.get("/search", params={"q": "DBMS exam hall"})
    assert response.status_code == 200
    body = response.json()
    assert body["weak"] is False and body["keyword_count"] == 1
    top = body["hits"][0]
    assert (top["rank"], top["title"], top["content"]) == (1, "Exam rules", EXAM)
    assert (top["vector_rank"], top["keyword_rank"]) == (1, 1)
    assert top["doc_date"] == "2025-07-16" and top["status"] == "published"


async def test_unrelated_query_is_marked_weak(db_client, db_session, settings, ws):
    await login(db_client, db_session, settings, ws)
    body = (await db_client.get("/search", params={"q": "cricket world cup"})).json()
    assert body["weak"] is True


@pytest.mark.parametrize(("role", "sees_draft"), [("member", False), ("staff", True)])
async def test_draft_preview_is_for_staff_only(db_client, db_session, settings, ws, role,
                                               sees_draft):  # fmt: skip
    await login(db_client, db_session, settings, ws, role)
    body = (
        await db_client.get("/search", params={"q": "DBMS viva", "preview_drafts": "true"})
    ).json()
    assert any("viva" in h["content"] for h in body["hits"]) is sees_draft


async def test_query_length_is_checked(db_client, db_session, settings, ws):
    await login(db_client, db_session, settings, ws)
    assert (await db_client.get("/search", params={"q": ""})).status_code == 422
    assert (await db_client.get("/search", params={"q": "x" * 501})).status_code == 422


async def test_guests_may_not_search(db_client, db_session, settings):
    demo = await make_workspace(db_session, is_demo=True)
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    assert (await db_client.get("/search", params={"q": "exam"})).status_code == 403


async def test_search_works_on_keywords_when_embeddings_are_down(
    app, db_client, db_session, settings, ws
):
    class DownEmbedder:
        dim = 1024

        async def embed(self, texts):
            raise EmbeddingError("down")

    app.state.embedder = DownEmbedder()
    await login(db_client, db_session, settings, ws)
    body = (await db_client.get("/search", params={"q": "DBMS exam hall"})).json()
    assert body["vector_count"] == 0 and len(body["hits"]) == 1


async def test_search_is_rate_limited(db_client, db_session, settings, ws, monkeypatch):
    import app.api.ask as ask_module

    monkeypatch.setattr(ask_module, "SEARCH_PER_MINUTE", 2)
    await login(db_client, db_session, settings, ws)
    statuses = [
        (await db_client.get("/search", params={"q": "exam"})).status_code for _ in range(3)
    ]
    assert statuses == [200, 200, 429]
