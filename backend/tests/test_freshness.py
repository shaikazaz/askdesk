"""Citation hints (Prompt 8B, 7.7): "changed by a later circular" and "newer version"."""

import datetime as dt

from app.services.authentication.permissions import Viewer
from app.services.rag.grounding.freshness import changed_by_hints, newer_versions
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_document, make_workspace
from tests.search_helpers import make_doc_with_chunks

CAL = {"n": 1, "title": "Academic Calendar AY 2026-27", "doc_date": "2026-07-02"}
C15 = {"n": 2, "title": "Circular 15", "doc_date": "2026-12-11"}
CATALOG = {"n": 3, "title": "Document catalog", "doc_date": "2026-12-17", "kind": "catalog"}


def test_the_older_source_is_marked_changed_by_the_newer_one():
    text = (
        "Classes start on 25 January 2027, changed by Circular 15 [S2]; the calendar said "
        "4 January 2027 [S1][S2]."
    )
    assert changed_by_hints(text, [CAL, C15]) == {
        1: {"title": "Circular 15", "doc_date": "2026-12-11"}
    }


def test_no_hint_without_change_words_or_with_one_source():
    assert (
        changed_by_hints("Classes start on 25 January [S2]. Exams in May [S1].", [CAL, C15]) == {}
    )
    assert changed_by_hints("The date was changed [S1].", [CAL, C15]) == {}
    assert changed_by_hints("Changed: see the list [S1][S3].", [CAL, CATALOG]) == {}


async def test_a_newer_published_version_is_found_for_its_group(db_session):
    ws = await make_workspace(db_session)
    old = await make_document(db_session, ws, status="replaced", doc_date=dt.date(2026, 12, 10))
    new = await make_document(
        db_session,
        ws,
        status="published",
        doc_date=dt.date(2026, 12, 16),
        version_group_id=old.version_group_id,
        version=2,
        title="Calendar (Revised v2)",
    )
    member = Viewer(workspace_id=ws.id, role="member")
    found = await newer_versions(db_session, member, [old.id, new.id], preview=False)
    assert found == {old.id: {"title": "Calendar (Revised v2)", "doc_date": "2026-12-16"}}


async def test_a_newer_version_the_viewer_cannot_see_is_not_named(db_session):
    ws = await make_workspace(db_session)
    old = await make_document(db_session, ws, status="published", doc_date=dt.date(2026, 1, 1))
    await make_document(
        db_session,
        ws,
        status="draft",
        version_group_id=old.version_group_id,
        version=2,
        title="Secret draft v2",
    )
    staff_only = await make_document(db_session, ws, status="replaced")
    await make_document(
        db_session,
        ws,
        status="published",
        visibility="staff",
        version_group_id=staff_only.version_group_id,
        version=2,
        title="Staff v2",
        doc_date=dt.date(2026, 2, 1),
    )
    member = Viewer(workspace_id=ws.id, role="member")
    assert await newer_versions(db_session, member, [old.id, staff_only.id], preview=False) == {}


async def test_ask_sends_the_hints_with_the_citations(app, db_client, db_session, settings):
    ws = await make_workspace(db_session)
    await make_doc_with_chunks(
        db_session,
        ws,
        ["Even semester classes commence on 04.01.2027."],
        title="Academic Calendar AY 2026-27",
        doc_date=dt.date(2026, 7, 2),
    )
    await make_doc_with_chunks(
        db_session,
        ws,
        ["Even semester classes commence on 25.01.2027 (earlier 04.01.2027)."],
        title="Circular 15",
        doc_date=dt.date(2026, 12, 11),
    )
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    use_llm(
        app,
        "Even semester classes commence on 25.01.2027 [S2]. This changed the calendar's "
        "04.01.2027 [S1][S2].",
    )
    _, events = await ask(db_client, "When do even semester classes commence?")
    done = last(events)
    cites = {c["title"]: c for c in done["citations"]}
    assert cites["Academic Calendar AY 2026-27"]["changed_by"]["title"] == "Circular 15"
    assert "changed_by" not in cites["Circular 15"]
