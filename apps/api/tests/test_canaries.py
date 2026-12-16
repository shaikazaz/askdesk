"""Canary tests (SPEC D1, H1 "canary"; CLAUDE.md rule 3): 0 leaks through any retrieval path.

A draft, a staff-only document and a replaced version each hold a secret word. Members and
guests search for each secret word in every way we have; none may ever come back.
(Guests live in the public demo workspace, so the canaries are planted there too.)
"""

import pytest

from app.services.permissions import Viewer
from app.services.search import hybrid_search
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
        db_session, viewer, "otterstaffcanary", EMBEDDER.vector("otterstaffcanary"),
        settings=settings,
    )  # fmt: skip
    assert leaked([h.chunk.content for h in result.hits]) == {"otterstaffcanary"}
