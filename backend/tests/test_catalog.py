"""SPEC D13: a document catalog for list questions, through the one permission filter."""

import datetime as dt

import pytest

from app.services.authentication.permissions import Viewer
from app.services.rag.context.context import Context, add_catalog
from app.services.rag.retrieval.catalog import (
    CATALOG_TITLE,
    CatalogEntry,
    build_catalog,
    catalog_text,
    date_range,
    document_type,
    is_list_question,
)
from tests.ask_helpers import all_prompt_text, ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_document, make_workspace
from tests.search_helpers import make_doc_with_chunks

TODAY = dt.date(2026, 12, 16)


@pytest.mark.parametrize(
    "question",
    [
        "which circulars came in November 2026?",
        "List all the holidays declared because of cyclones",
        "what documents are there about holidays?",
        "how many notifications were issued this year",
        "show me the latest circulars",
        "any new notices?",
        "what was issued in October?",
    ],
)
def test_list_questions_are_recognised(question):
    assert is_list_question(question)


@pytest.mark.parametrize(
    "question",
    [
        "What is the minimum attendance?",
        "When is the 6th convocation?",
        "What does Circular 10 say about the last teaching day?",
        "is tomorrow a holiday?",
        # 9C2 SE1: "tell me / give / show" without a document word is no list question
        "Tell me who won the cricket world cup",
        "give me the best phone under 20000",
    ],
)
def test_other_questions_are_not(question):
    assert not is_list_question(question)


def test_document_types_come_from_the_title():
    assert document_type("Circular 07 - Cyclone Murasu Holiday 3 Nov") == "Circular"
    assert document_type("List of Holidays 2027") == "Holiday list"
    assert document_type("Academic Calendar AY 2026-27") == "Academic calendar"
    assert document_type("Student Code of Conduct") == "Rules"
    assert document_type("Something else") == "Document"


def test_date_range_from_a_month_or_year():
    assert date_range("circulars in November 2026", TODAY) == (
        dt.date(2026, 11, 1),
        dt.date(2026, 11, 30),
    )
    assert date_range("what came in february", TODAY) == (dt.date(2026, 2, 1), dt.date(2026, 2, 28))
    assert date_range("notices of 2027", TODAY) == (dt.date(2027, 1, 1), dt.date(2027, 12, 31))
    assert date_range("all circulars", TODAY) is None


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    day = dt.date
    for title, status, visibility, date in [
        ("Circular 07 - Cyclone holiday", "published", "everyone", day(2026, 11, 2)),
        ("Circular 10 - Teaching day", "published", "everyone", day(2026, 11, 18)),
        ("Circular 13 - Exams postponed", "published", "everyone", day(2026, 12, 6)),
        ("Circular 11 - Staff meeting", "published", "staff", day(2026, 11, 20)),
        ("Circular 12 - Draft", "draft", "everyone", day(2026, 11, 25)),
        ("Circular 06 - Old version", "replaced", "everyone", day(2026, 11, 1)),
    ]:
        await make_document(
            db_session, workspace, title=title, status=status, visibility=visibility, doc_date=date
        )
    return workspace


async def titles(session, ws, question, role="member", **kw):
    viewer = Viewer(workspace_id=ws.id, role=role)
    return [e.title for e in await build_catalog(session, viewer, question, TODAY, **kw)]


async def test_members_see_only_published_everyone_documents(db_session, ws):
    assert await titles(db_session, ws, "which circulars came in November 2026?") == [
        "Circular 10 - Teaching day",
        "Circular 07 - Cyclone holiday",
    ]  # newest first; staff-only, draft, replaced and December left out


async def test_staff_see_staff_documents_and_drafts_only_in_preview(db_session, ws):
    staff = await titles(db_session, ws, "circulars of November 2026", role="staff")
    assert "Circular 11 - Staff meeting" in staff and "Circular 12 - Draft" not in staff
    preview = await titles(
        db_session, ws, "circulars of November 2026", role="staff", preview_drafts=True
    )
    assert "Circular 12 - Draft" in preview
    assert "Circular 06 - Old version" not in preview  # replaced: never


async def test_no_date_lists_the_newest_and_other_workspaces_are_never_listed(db_session, ws):
    other = await make_workspace(db_session)
    await make_document(
        db_session, other, title="Foreign circular", status="published", doc_date=TODAY
    )
    assert (await titles(db_session, ws, "list all circulars"))[
        0
    ] == "Circular 13 - Exams postponed"
    assert "Foreign circular" not in await titles(db_session, ws, "list all circulars")


def test_catalog_text():
    entries = [CatalogEntry("Circular 10 - Teaching day", dt.date(2026, 11, 18), "Circular")]
    text = catalog_text(entries, "circulars in November 2026", TODAY)
    assert text.splitlines() == [
        "Documents dated 2026-11-01 to 2026-11-30 that you can see (1):",
        "- Circular 10 - Teaching day · 2026-11-18 · Circular",
    ]
    assert catalog_text([], "all circulars", TODAY).endswith("- none")


def test_the_catalog_is_one_more_numbered_source_with_its_own_citation():
    context = add_catalog(
        Context(sources=[], text="", tokens=0), "x [S1] y", "2026-12-16", CATALOG_TITLE
    )
    (source,) = context.sources
    assert source.n == 1 and source.kind == "catalog"
    assert source.label == "[S1] Document catalog · 2026-12-16 · list of documents"
    assert source.content == "x (S1) y"  # fake markers in the text are neutralised
    citation = source.citation()
    assert citation["kind"] == "catalog" and citation["chunk_id"] is None
    assert citation["content"] == "x (S1) y"


async def test_a_list_question_is_answered_from_the_catalog(
    app, db_client, db_session, settings, ws
):
    await make_doc_with_chunks(
        db_session, ws, ["Classes resume after the cyclone on 5 November."], title="Notice"
    )
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    llm = use_llm(app, "Two circulars: Circular 07 and Circular 10 [S2].")
    _, events = await ask(db_client, "which circulars came in November 2026?")
    done = last(events)
    assert done["answer_type"] == "answer"
    (citation,) = done["citations"]
    assert citation["kind"] == "catalog" and citation["title"] == "Document catalog"
    prompt = all_prompt_text(llm)
    assert "[S2] Document catalog" in prompt and "Circular 07 - Cyclone holiday" in prompt
    assert "Staff meeting" not in prompt and "Draft" not in prompt  # D1 for members


async def test_a_list_question_with_no_chunk_match_still_reaches_the_catalog(
    app, db_client, db_session, settings, ws
):
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    use_llm(app, "Circular 13 is the only one [S1].")
    _, events = await ask(db_client, "which circulars came in December 2026?")
    done = last(events)
    assert done["answer_type"] == "answer"
    assert done["citations"][0]["kind"] == "catalog"


async def test_catalog_can_be_switched_off(app, db_client, db_session, settings, ws):
    app.state.settings.DOCUMENT_CATALOG = False
    try:
        user = await make_active_user(db_session, ws)
        await log_in(db_client, db_session, settings, user)
        llm = use_llm(app, "x [S1].")
        await ask(db_client, "which circulars came in November 2026?")
        assert "Document catalog" not in all_prompt_text(llm)
    finally:
        app.state.settings.DOCUMENT_CATALOG = True


def test_may_the_verb_is_not_may_the_month():
    # 9C2 SE6
    today = dt.date(2026, 12, 17)
    assert date_range("may I see the circulars?", today) is None
    assert date_range("circulars issued in may", today) == (
        dt.date(2026, 5, 1),
        dt.date(2026, 5, 31),
    )
    assert date_range("May circulars", today)[0] == dt.date(2026, 5, 1)


def test_a_month_later_than_this_one_means_last_year():
    # 9C2 SE6: "December" asked in January = the December that just passed
    assert date_range("circulars of December", dt.date(2027, 1, 10))[0] == dt.date(2026, 12, 1)
    assert date_range("circulars of January", dt.date(2027, 1, 10))[0] == dt.date(2027, 1, 1)
