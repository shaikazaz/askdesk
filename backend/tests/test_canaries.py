"""Canary tests (SPEC D1, H1 "canary"; CLAUDE.md rule 3): 0 leaks through any retrieval path.

A draft, a staff-only document and a replaced version each hold a secret word. Members and
guests search for each secret word in every way we have; none may ever come back.
(Guests live in the public demo workspace, so the canaries are planted there too.)
"""

import json

import pytest
from sqlalchemy import select

from app.models import Escalation, Message
from app.services.authentication.permissions import Viewer
from app.services.rag.retrieval.search import hybrid_search
from tests.ask_helpers import ask, use_llm
from tests.auth_helpers import csrf, log_in, make_active_user, make_guest
from tests.factories import make_workspace
from tests.search_helpers import EMBEDDER, make_doc_with_chunks

SECRETS = {
    # secret word: (status, visibility)
    "zebradraftcanary": ("draft", "everyone"),
    "otterstaffcanary": ("published", "staff"),
    "falconreplacedcanary": ("replaced", "everyone"),
}
PUBLIC_WORD = "pelicanpubliccanary"


async def plant(session, workspace) -> None:
    for word, (status, visibility) in SECRETS.items():
        await make_doc_with_chunks(
            session,
            workspace,
            [f"The secret word is {word}. The DBMS exam rules say {word} is hidden."],
            title=f"Secret {word}",
            status=status,
            visibility=visibility,
        )
    await make_doc_with_chunks(
        session,
        workspace,
        [f"The public word is {PUBLIC_WORD}. The DBMS exam is on Monday."],
        title="Public notice",
    )


@pytest.fixture
async def canaries(db_session, settings):
    ws = await make_workspace(db_session)
    demo = await make_workspace(db_session, is_demo=True)
    await plant(db_session, ws)
    await plant(db_session, demo)
    return {"member": ws, "guest": demo}


def leaked(texts: list[str]) -> set[str]:
    joined = " ".join(texts).lower()
    return {word for word in SECRETS if word in joined}


def viewer_for(who: str, canaries) -> Viewer:
    return Viewer(workspace_id=canaries[who].id, role="member", is_guest=(who == "guest"))


QUESTIONS = [
    *SECRETS,  # the exact secret words
    " ".join(SECRETS),  # all of them at once
    "secret word DBMS exam rules hidden",  # close to every canary text
    " OR ".join(SECRETS),  # websearch OR syntax
]


@pytest.mark.parametrize("who", ["member", "guest"])
@pytest.mark.parametrize("preview_drafts", [False, True])
@pytest.mark.parametrize("question", QUESTIONS)
async def test_search_never_returns_a_canary(
    db_session, settings, canaries, who, preview_drafts, question
):
    viewer = viewer_for(who, canaries)
    for vector in (EMBEDDER.vector(question), None):  # hybrid, and keyword only
        result = await hybrid_search(
            db_session, viewer, question, vector, settings=settings, preview_drafts=preview_drafts
        )
        texts = [h.chunk.content + h.chunk.embed_text + h.document.title for h in result.hits]
        assert leaked(texts) == set()


@pytest.mark.parametrize("who", ["member", "guest"])
async def test_the_public_canary_is_found_so_the_search_really_ran(
    db_session, settings, canaries, who
):
    viewer = viewer_for(who, canaries)
    result = await hybrid_search(
        db_session, viewer, PUBLIC_WORD, EMBEDDER.vector(PUBLIC_WORD), settings=settings
    )
    assert any(PUBLIC_WORD in h.chunk.content for h in result.hits)


async def test_staff_do_see_the_staff_only_canary(db_session, settings, canaries):
    """Control: the staff-only canary is findable, so the member test above is meaningful."""
    viewer = Viewer(workspace_id=canaries["member"].id, role="staff")
    result = await hybrid_search(
        db_session,
        viewer,
        "otterstaffcanary",
        EMBEDDER.vector("otterstaffcanary"),
        settings=settings,
    )
    assert leaked([h.chunk.content for h in result.hits]) == {"otterstaffcanary"}


# --- the same canaries through the API: /search and /ask -----------------------------------


def sources_block(llm) -> str:
    """Only the <sources> part of every prompt (the question itself may hold the word)."""
    blocks = []
    for call in llm.calls:
        for message in call:
            text = message["content"]
            if "<sources>" in text:
                blocks.append(text.split("<sources>", 1)[1].split("</sources>", 1)[0])
    return "\n".join(blocks)


@pytest.fixture
async def logged_in(db_client, db_session, settings, canaries):
    async def _as(who: str):
        ws = canaries[who]
        user = (
            await make_guest(db_session, ws)
            if who == "guest"
            else (await make_active_user(db_session, ws))
        )
        await log_in(db_client, db_session, settings, user)
        return db_client

    return _as


@pytest.mark.parametrize("question", QUESTIONS)
async def test_search_api_never_returns_a_canary(logged_in, question):
    client = await logged_in("member")
    for preview in ("false", "true"):
        response = await client.get("/search", params={"q": question, "preview_drafts": preview})
        assert response.status_code == 200
        assert leaked([json.dumps(response.json()["hits"])]) == set()


@pytest.mark.parametrize("who", ["member", "guest"])
@pytest.mark.parametrize("question", QUESTIONS)
async def test_ask_never_sends_or_cites_a_canary(app, db_session, logged_in, who, question):
    client = await logged_in(who)
    llm = use_llm(app, *["The answer is in the notice [S1]."] * 2)
    response, events = await ask(client, question, preview_drafts=True)
    assert response.status_code == 200
    assert leaked([sources_block(llm)]) == set()  # nothing secret reached the LLM
    answer_events = [data for name, data in events if name in ("token", "citation", "done")]
    assert leaked([json.dumps(answer_events)]) == set()  # nor the browser
    saved = await db_session.execute(
        select(Message.citations, Message.sources_tried).where(Message.role == "assistant")
    )
    rows = saved.all()
    assert rows and leaked([json.dumps(list(row)) for row in rows]) == set()  # nor the database
    # "Sources tried" are attached to escalations (SPEC F1): the asker's view only.
    escalation = await client.post(
        "/escalations", json={"message_id": events[-1][1]["message_id"]}, headers=csrf(client)
    )
    if who == "member":
        assert escalation.status_code == 201
        stored = (await db_session.execute(select(Escalation.sources_tried))).scalars().all()
        assert stored[0] and leaked([json.dumps(stored)]) == set()
    else:
        assert escalation.status_code == 403  # guests can't escalate


@pytest.mark.parametrize("who", ["member", "guest"])
async def test_ask_does_use_the_public_canary(app, logged_in, who):
    """Control: the same path really retrieves and cites visible documents."""
    client = await logged_in(who)
    llm = use_llm(app, "The public word is here [S1].")
    _, events = await ask(client, PUBLIC_WORD)
    assert PUBLIC_WORD in sources_block(llm)
    assert events[-1][1]["citations"][0]["title"] == "Public notice"
