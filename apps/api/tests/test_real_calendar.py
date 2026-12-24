"""D88: the owner's questions of 24 Dec 2026 on the real amended calendar. The file is private
(never in Git), so these tests skip where it is not; test_request.py checks the same rules on
invented documents everywhere."""

import datetime as dt
import re
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import Chunk
from app.providers.base import LLMNoRetry
from app.providers.fakes import FakeLLM
from app.trace_document import read_file
from tests.ask_helpers import ask, last, use_llm, use_llms
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_document, make_workspace
from tests.search_helpers import add_chunk

NAME = "fixtures/amended-calendar-2026-27.pdf"
PLACES = [Path("/private_eval") / NAME]
if len(Path(__file__).resolve().parents) > 3:
    PLACES.append(Path(__file__).resolve().parents[3] / "private" / "eval" / NAME)
FILE = next((p for p in PLACES if p.is_file()), None)
pytestmark = pytest.mark.skipif(FILE is None, reason="the private calendar is not here")

FOUR = [
    ("28.10.2026 to 05.11.2026", "Wednesday to Thursday", 1),
    ("29.10.2026 to 06.11.2026", "Thursday to Friday", 1),
    ("19.04.2027 to 30.04.2027", "Monday to Friday", 2),
    ("21.04.2027 to 30.04.2027", "Wednesday to Friday", 2),
]
A = (
    "Compare the end-term feedback window and examination registration period for both odd and "
    "even semesters. Give the exact starting dates, ending dates, and weekdays for all four "
    "periods."
)
B = "Compare the end-term feedback and examination registration periods for odd and even semesters."
C = (
    "Show when feedback submission and examination registration open and close in each "
    "semester, including the weekdays."
)
D = (
    "What are the monthly working days in the even semester from January to June 2027? Give "
    "every month's value and the printed semester total."
)
E = (
    "Give me all six CLA-1, CLA-2 and CLA-3 marks submission deadlines for both semesters. "
    "Arrange them chronologically and flag any dates that appear inconsistent with the academic "
    "year."
)


@pytest.fixture
async def student(db_client, db_session, settings):
    title, day = "Amended Calendar for AY 2026-2027", dt.date(2026, 12, 22)
    workspace = await make_workspace(db_session)
    document = await make_document(
        db_session, workspace, title=title, status="published", doc_date=day
    )
    for i, hit in enumerate(read_file(FILE, title=title, day=day, settings=settings)):
        c = hit.chunk
        await add_chunk(db_session, document, c.content, index=i, page=c.page, section=c.section)
    await log_in(db_client, db_session, settings, await make_active_user(db_session, workspace))


async def answer(client, question):
    return last((await ask(client, question))[1])


async def cited(data, line, session):
    (marker,) = set(re.findall(r"\[(S\d+)\]", line))
    (citation,) = [c for c in data["citations"] if c["marker"] == marker]
    chunk = await session.scalar(select(Chunk).where(Chunk.id == citation["chunk_id"]))
    assert citation["page"] == chunk.page
    return chunk


@pytest.mark.parametrize("question", [A, B, C])
async def test_the_four_periods(app, db_client, db_session, student, question):
    llm = use_llm(app, "never asked [S1].")
    data = await answer(db_client, question)
    assert (llm.calls, data["status"]) == ([], "COMPLETE")
    lines = [x for x in data["content"].splitlines() if x.startswith("- ")]
    assert len(lines) == 4
    for line, (days, weekdays, page) in zip(lines, FOUR, strict=True):
        assert days in line and weekdays in line
        chunk = await cited(data, line, db_session)
        assert chunk.page == page and days.replace(" to ", " ") in chunk.content


async def test_the_months_of_the_even_semester(app, db_client, student):
    text = (await answer(db_client, D))["content"]
    months = ["January-27 4", "February-27 20", "March-27 20", "April-27 18", "May-27 16"]
    assert ", ".join([*months, "June-27 8"]) in text
    assert "91 (as printed)" in text
    assert "add up to 86, not to the printed total of 91 (difference 5)" in text


async def test_the_six_deadlines(app, db_client, student):
    """The PDF prints 29.04.2027, Thursday, for CLA-2 of the even semester, and that is right."""
    data = await answer(db_client, E)
    lines = [x for x in data["content"].splitlines() if x.startswith("- ")]
    assert [re.search(r"CLA-\d.*?: (.*?) \[", x)[1] for x in lines] == [
        "23.09.2026, Wednesday", "02.11.2026, Monday", "27.11.2026, Friday",
        "16.03.2027, Tuesday", "29.04.2027, Thursday", "19.05.2027, Wednesday",
    ]  # fmt: skip
    assert "nothing looks wrong" in data["content"] and "Please check" not in data["content"]


async def test_an_exam_that_is_not_in_the_calendar(app, db_client, student):
    use_llm(app, "NOT_FOUND", "NOT_FOUND")
    data = await answer(
        db_client, "When is the Database Management Systems theory exam for section B?"
    )
    assert data["answer_type"] == "not_found"


async def test_a_mixed_question_keeps_what_is_there(app, db_client, student):
    class Down(FakeLLM):
        async def stream(self, messages, **options):
            raise LLMNoRetry("down", kind="daily_limit")
            yield ""

    use_llms(app, Down(provider="groq"), Down(provider="ollama"))
    data = await answer(
        db_client, "Give the examination registration dates for both semesters and the mess menu."
    )
    assert FOUR[1][0] in data["content"] and FOUR[3][0] in data["content"]
    assert "I found nothing I could check about: mess menu" in data["content"]
    assert data["status"] == "PARTIAL"


# --- D89: the evaluation of 24 Dec 2026 ---------------------------------------------------------


async def test_both_semesters_sums_and_printed_totals(app, db_client, student):
    llm = use_llm(app, "never asked [S1].")
    data = await answer(
        db_client,
        "Compare the monthly working days and printed totals for odd and even semesters. "
        "Calculate both monthly sums and identify any discrepancies.",
    )
    assert (llm.calls, data["status"]) == ([], "COMPLETE")
    for part in (
        "0 + 19 + 20 + 20 + 20 + 17 = 96",
        "The sum and the printed total are the same (96)",
        "4 + 20 + 20 + 18 + 16 + 8 = 86",
        "not to the printed total of 91 (difference 5)",
        "96 + 86 = 182",
        "96 + 91 = 187",
        "187 - 182 = 5",
    ):
        assert part in data["content"]
    assert {c["page"] for c in data["citations"]} == {3, 4}


@pytest.mark.parametrize(
    "question",
    [
        "What is the assessment marks submission deadline for both semesters?",
        "What are the assessment marks submission deadlines for project, seminar, internship "
        "and practical courses in both semesters?",
    ],
)
async def test_the_assessment_marks_deadline(app, db_client, db_session, student, question):
    use_llm(app, "never asked [S1].")
    data = await answer(db_client, question)
    lines = [x for x in data["content"].splitlines() if x.startswith("- ")]
    assert ["30.11.2026, Monday" in lines[0], "21.05.2027, Friday" in lines[1]] == [True, True]
    assert len(lines) == 2
    assert [(await cited(data, x, db_session)).page for x in lines] == [1, 2]


STUDENT_EVENTS = [
    "01.01.2027", "12.01.2027", "14.01.2027", "23.01.2027",
    "25.01.2027", "26.01.2027", "18.02.2027 to 19.02.2027", "21.02.2027",
]  # fmt: skip


@pytest.mark.parametrize(
    "question",
    [
        "What events are organised by the Directorate of Student Affairs in January-February 2027?",
        "List all Student Affairs events in January and February 2027 with dates and weekdays.",
        "List all events organised by the Directorate of Student Affairs in January and February "
        "2027 in chronological order with weekdays.",
    ],
)
async def test_the_eight_student_affairs_events(app, db_client, student, question):
    llm = use_llm(app, "NOT_FOUND", "NOT_FOUND")
    data = await answer(db_client, question)
    lines = [x for x in data["content"].splitlines() if x.startswith("- ")]
    assert [re.search(r": ([\d. to]+),", x)[1] for x in lines] == STUDENT_EVENTS
    assert llm.calls == []


async def test_the_scan_of_the_whole_calendar(app, db_client, student):
    """04.01.2027 (Monday) and 29.04.2027 (Thursday) are printed right: not in the list."""
    use_llm(app, "never asked [S1].")
    data = await answer(
        db_client,
        "Scan the academic calendar and identify any date anomalies, incorrect weekdays or "
        "suspicious years.",
    )
    for part in ("31.12.2026 to 01.01.2026", "03.03.2025", "31.09.2027", "05.10.2026", "91"):
        assert part in data["content"]
    assert "04.01.202" not in data["content"] and "29.04.202" not in data["content"]


async def test_a_working_day_is_no_exam_date(app, db_client, student):
    copied = (
        "The DBMS exam is on 14 November 2026, changed by Circular 4 dated 30 Oct 2026 [S{n}]. "
        "It was first set for 12 November 2026 [S{n}]."
    )
    everywhere = " ".join(copied.format(n=n) for n in range(1, 7))
    use_llm(app, everywhere, everywhere)
    data = await answer(
        db_client,
        "Give me the exact date and time of the CSE end-term examination for Database "
        "Management System.",
    )
    assert data["answer_type"] == "not_found"
    assert "November 2026" not in data["content"]
