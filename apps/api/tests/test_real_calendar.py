"""D88, D100: the owner's questions on the real amended calendar. Everything the answer needs must
be in what the one AI call reads. The file is private (never in Git), so these tests skip where it
is not; tests/test_reading.py checks the same rules on invented documents everywhere."""

import datetime as dt
from pathlib import Path

import pytest

from app.ingest.chunking import count_tokens
from app.services.ingest import prepare
from tests.ask_helpers import ask, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_document, make_workspace
from tests.search_helpers import add_chunk

NAME = "fixtures/amended-calendar-2026-27.pdf"
PLACES = [Path("/private_eval") / NAME]
if len(Path(__file__).resolve().parents) > 3:
    PLACES.append(Path(__file__).resolve().parents[3] / "private" / "eval" / NAME)
FILE = next((p for p in PLACES if p.is_file()), None)
pytestmark = pytest.mark.skipif(FILE is None, reason="the private calendar is not here")

CASES = [
    (
        "Compare the end-term feedback and examination registration periods for odd and even "
        "semesters.",
        ["28.10.2026 to 05.11.2026", "29.10.2026 to 06.11.2026", "19.04.2027 to 30.04.2027"],
    ),
    (
        "What are the monthly working days in the even semester from January to June 2027?",
        ["January-27", "June-27", "| 91"],
    ),
    (
        "Give me all six CLA-1, CLA-2 and CLA-3 marks submission deadlines for both semesters.",
        ["23.09.2026", "02.11.2026", "27.11.2026", "16.03.2027", "29.04.2027", "19.05.2027"],
    ),
    (
        "What is the assessment marks submission deadline for both semesters?",
        ["30.11.2026", "21.05.2027"],
    ),
    (
        "List all Student Affairs events in January and February 2027 with dates and weekdays.",
        ["01.01.2027", "12.01.2027", "14.01.2027", "23.01.2027", "25.01.2027", "26.01.2027",
         "18.02.2027 to 19.02.2027", "21.02.2027"],
    ),
]  # fmt: skip


@pytest.fixture
async def student(db_client, db_session, settings):
    title, day = "Amended Calendar for AY 2026-2027", dt.date(2026, 12, 22)
    workspace = await make_workspace(db_session)
    document = await make_document(
        db_session, workspace, title=title, status="published", doc_date=day
    )
    made = prepare(
        FILE.read_bytes(), "application/pdf", title=title, doc_date=day, roll_pattern=None,
        settings=settings,
    )  # fmt: skip
    for i, (c, embed) in enumerate(zip(made.chunks, made.embed_texts, strict=True)):
        chunk = await add_chunk(
            db_session, document, c.content, index=i, page=c.page, section=c.section
        )
        chunk.embed_text = embed
    await db_session.flush()
    await log_in(db_client, db_session, settings, await make_active_user(db_session, workspace))


@pytest.mark.parametrize(("question", "facts"), CASES)
async def test_the_ai_reads_every_fact_it_needs(app, db_client, student, question, facts):
    llm = use_llm(app, "NOT_FOUND")
    # the test embedder gives low similarities; this test is about what is read
    app.state.settings = app.state.settings.model_copy(update={"SEARCH_MIN_SIMILARITY": 0.0})
    await ask(db_client, question)
    (messages,) = llm.calls  # one call
    read = messages[-1]["content"]
    assert [f for f in facts if f not in read] == []
    assert sum(count_tokens(m["content"]) for m in messages) < 7000  # Groq: 8,000 a minute


async def test_an_exam_that_is_not_in_the_calendar(app, db_client, student):
    use_llm(app, "The DBMS exam is on 14 November 2026, changed by Circular 4 [S1].")
    _, events = await ask(db_client, "When is the DBMS theory exam for section B?")
    assert events[-1][1]["answer_type"] == "not_found"
