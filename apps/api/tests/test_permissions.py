"""The one permission filter (SPEC B3, B6, D1; CLAUDE.md rule 3).

Canary chunks are planted in every document state that must stay hidden. The test fails
if any canary reaches a viewer who must not see it.
"""

import datetime as dt

import pytest
from sqlalchemy import select

from app.models import Chunk, Document
from app.services.permissions import Viewer, document_filter, visible_chunks
from tests.factories import make_document, make_workspace

PLANTED = {
    # label: (status, visibility)
    "published-everyone": ("published", "everyone"),
    "published-staff": ("published", "staff"),
    "draft-everyone": ("draft", "everyone"),
    "draft-staff": ("draft", "staff"),
    "processing": ("processing", "everyone"),
    "failed": ("failed", "everyone"),
    "replaced": ("replaced", "everyone"),
    "unpublished": ("unpublished", "everyone"),
}
NEVER = {"processing", "failed", "replaced", "unpublished", "other-workspace"}


@pytest.fixture
async def planted(db_session):
    ws = await make_workspace(db_session)
    other = await make_workspace(db_session)
    docs = {label: (ws, *spec) for label, spec in PLANTED.items()}
    docs["other-workspace"] = (other, "published", "everyone")
    for label, (workspace, status, visibility) in docs.items():
        doc = await make_document(
            db_session,
            workspace,
            status=status,
            visibility=visibility,
            doc_date=dt.date(2025, 1, 1),
        )
        db_session.add(
            Chunk(
                workspace_id=workspace.id,
                document_id=doc.id,
                chunk_index=0,
                content=f"CANARY-{label}",
                embed_text=f"CANARY-{label}",
                token_count=1,
            )
        )
    await db_session.flush()
    return ws


async def seen(session, viewer: Viewer, preview_drafts: bool = False) -> set[str]:
    rows = await session.execute(visible_chunks(viewer, preview_drafts=preview_drafts))
    return {c.content.removeprefix("CANARY-") for c in rows.scalars()}


@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize(
    "viewer_kw",
    [{"role": "member"}, {"role": "member", "is_guest": True}, {"role": "staff", "is_guest": True}],
)
async def test_members_and_guests_see_only_published_for_everyone(
    db_session, planted, viewer_kw, preview
):
    viewer = Viewer(workspace_id=planted.id, **viewer_kw)
    assert await seen(db_session, viewer, preview) == {"published-everyone"}


@pytest.mark.parametrize("role", ["staff", "admin"])
async def test_staff_see_published_of_any_visibility(db_session, planted, role):
    viewer = Viewer(workspace_id=planted.id, role=role)
    assert await seen(db_session, viewer) == {"published-everyone", "published-staff"}


@pytest.mark.parametrize("role", ["staff", "admin"])
async def test_staff_draft_preview_adds_drafts_only(db_session, planted, role):
    viewer = Viewer(workspace_id=planted.id, role=role)
    assert await seen(db_session, viewer, preview_drafts=True) == {
        "published-everyone",
        "published-staff",
        "draft-everyone",
        "draft-staff",
    }


@pytest.mark.parametrize("role", ["member", "staff", "admin"])
@pytest.mark.parametrize("preview", [False, True])
async def test_hidden_states_and_other_workspaces_never_leak(db_session, planted, role, preview):
    leaks = await seen(db_session, Viewer(workspace_id=planted.id, role=role), preview) & NEVER
    assert leaks == set()


async def test_document_filter_matches_the_chunk_filter(db_session, planted):
    viewer = Viewer(workspace_id=planted.id, role="member")
    titles = (await db_session.execute(select(Document.id).where(document_filter(viewer)))).all()
    assert len(titles) == 1


def test_viewer_from_current_user():
    class FakeUser:
        is_guest = True

    class FakeCurrent:
        workspace_id = "ws"
        role = "member"
        user = FakeUser()

    viewer = Viewer.of(FakeCurrent())
    assert (viewer.workspace_id, viewer.role, viewer.is_guest, viewer.is_staff) == (
        "ws",
        "member",
        True,
        False,
    )
