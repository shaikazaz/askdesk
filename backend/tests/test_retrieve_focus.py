"""D80: retrieval with the question's focus, on a real database: the named document gets its
best parts, other academic years go last, and the permission filter still decides."""

import datetime as dt

import pytest

from app.services.authentication.permissions import Viewer
from app.services.rag.retrieval.retrieve import retrieve
from tests.factories import make_workspace
from tests.search_helpers import EMBEDDER, make_doc_with_chunks

TODAY = dt.date(2026, 12, 22)
NOISE = [f"Notice {i} about the odd semester end term exam window dates." for i in range(3)]


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session)


async def titles_and_text(session, ws, question, settings, *, role="member", **extra):
    found = await retrieve(
        session,
        Viewer(ws.id, role),
        question,
        settings=settings,
        embedder=EMBEDDER,
        today=TODAY,
        **extra,
    )
    return found, [(h.document.title, h.chunk.content) for h in found.result.hits]


async def test_a_named_document_comes_first_with_its_best_part(db_session, settings, ws):
    for i in range(6):
        await make_doc_with_chunks(db_session, ws, NOISE, title=f"Circular {20 + i} - Exams")
    parts = ["Hostel rooms open in June.", "Exam window: 4 to 19 January.", "Bus routes change."]
    await make_doc_with_chunks(db_session, ws, parts, title="Circular 34 - Mixed notice")
    question = "According to circular 34, what is the odd semester end term exam window?"
    found, hits = await titles_and_text(db_session, ws, question, settings)
    assert found.named == ["Circular 34 - Mixed notice"]
    assert hits[0] == ("Circular 34 - Mixed notice", "Exam window: 4 to 19 January.")


async def test_other_academic_years_go_last_but_stay(db_session, settings, ws):
    text = ["Odd semester end term exam window: see the dates."]
    for year in ("2025-26", "2026-27", "2027-28"):
        await make_doc_with_chunks(db_session, ws, text, title=f"Academic Calendar AY {year}")
    ask = "When is the odd semester end term exam window?"
    _, hits = await titles_and_text(db_session, ws, ask, settings)
    assert hits[0][0] == "Academic Calendar AY 2026-27" and len(hits) == 3
    _, hits = await titles_and_text(db_session, ws, ask[:-1] + " in AY 2027-28?", settings)
    assert hits[0][0] == "Academic Calendar AY 2027-28"


async def test_naming_a_hidden_document_never_shows_it(db_session, settings, ws):
    other = await make_workspace(db_session)
    line = ["Exam window secret dates."]
    await make_doc_with_chunks(db_session, ws, line, title="Circular 41 - S", visibility="staff")
    await make_doc_with_chunks(db_session, ws, line, title="Circular 42 - D", status="draft")
    await make_doc_with_chunks(db_session, ws, line, title="Circular 43 - R", status="replaced")
    await make_doc_with_chunks(db_session, other, line, title="Circular 44 - O")
    await make_doc_with_chunks(db_session, ws, ["Open notice."], title="Circular 45 - P")
    question = "What do circulars 41, 42, 43, 44 and 45 say about the exam window?"
    found, hits = await titles_and_text(db_session, ws, question, settings)
    assert found.named == ["Circular 45 - P"]
    assert {title for title, _ in hits} == {"Circular 45 - P"}
    found, _ = await titles_and_text(db_session, ws, question, settings, role="staff")
    assert sorted(found.named) == ["Circular 41 - S", "Circular 45 - P"]


async def test_each_part_of_a_question_is_searched(db_session, settings, ws):
    for i in range(9):
        await make_doc_with_chunks(db_session, ws, [NOISE[0]], title=f"Circular {20 + i} - Exams")
    await make_doc_with_chunks(db_session, ws, ["Hostel mess fee refund rules."], title="Mess")
    question = "When is the odd semester end term exam window and what are hostel mess fee rules?"
    found, hits = await titles_and_text(db_session, ws, question, settings)
    assert len(found.parts) == 2 and "Mess" in {title for title, _ in hits}
    off = settings.model_copy(update={"SEARCH_PARTS": False, "SEARCH_FOCUS": False})
    found, _ = await titles_and_text(db_session, ws, question, off)
    assert found.parts == [] and found.named == []
