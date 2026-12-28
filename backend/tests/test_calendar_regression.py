"""D95, D100: the owner's regression list of 25 Dec 2026 on the real amended calendar. Every date
the answer needs must be in what the one AI call reads. The file is private (never in Git), so
these tests skip where it is not; test_reading.py checks the same rules on invented documents."""

import pytest

from tests.ask_helpers import ask, last, use_llm
from tests.test_real_calendar import FILE, student  # noqa: F401 (the fixture)

pytestmark = [
    pytest.mark.skipif(FILE is None, reason="the private calendar is not here"),
    pytest.mark.usefixtures("student"),
]
ARREAR = "last date for arrear course re-registration"
ECE = "events organized by the Department of Electronics and Communication Engineering"
QAIC = "International Conference on Quantum, Artificial Intelligence, and Connected Systems"


@pytest.mark.parametrize(
    ("question", "facts"),
    [
        pytest.param("When do odd semester classes commence?", ["03.08.2026"], id="R01"),
        pytest.param("When do even semester classes commence?", ["25.01.2027"], id="R02"),
        pytest.param(f"If a student is in the 8th semester B.Tech programme, what is the {ARREAR}?",
                     ["28.01.2027"], id="R03"),
        pytest.param(f"What is the {ARREAR} in the even semester for B.Tech students who are not "
                     "in the 8th semester?", ["11.02.2027"], id="R04"),
        pytest.param(f"When is the {QAIC}?", ["12.11.2026", "14.11.2026", "Tentative"], id="R05"),
        pytest.param("When does the even semester begin, and when does its end-term examination "
                     "window start?", ["25.01.2027", "24.05.2027"], id="R06"),
        pytest.param("How many days after the last day of teaching does the even semester end-term "
                     "examination window begin?", ["20.05.2027", "24.05.2027"], id="R07"),
        pytest.param("How many days separate the commencement of odd semester classes and the last "
                     "day of teaching?", ["03.08.2026", "30.11.2026"], id="R08"),
        pytest.param(f"List all {ECE} during the odd semester.",
                     ["03.09.2026", "02.11.2026", "18.11.2026", "25.11.2026"], id="R09"),
        pytest.param("How many working days are there in the even semester?", ["91"], id="R11"),
        pytest.param("When is the 30th Academic Council Meeting?", ["30.10.2026"], id="R14"),
        pytest.param("When are the midterm examinations in both semesters?",
                     ["05.10.2026", "08.10.2026", "15.03.2027", "18.03.2027"], id="R15"),
    ],
)  # fmt: skip
async def test_the_ai_reads_the_dates_it_needs(app, db_client, question, facts):
    llm = use_llm(app, "NOT_FOUND")
    app.state.settings = app.state.settings.model_copy(update={"SEARCH_MIN_SIMILARITY": 0.0})
    await ask(db_client, question)
    read = llm.calls[-1][-1]["content"]
    assert [f for f in facts if f not in read] == []


@pytest.mark.parametrize(
    "question",
    [
        pytest.param("What is the hostel fee?", id="R12"),
        pytest.param("What is the minimum attendance percentage required?", id="R13"),
    ],
)
async def test_what_the_calendar_does_not_say_is_not_answered(app, db_client, question):
    use_llm(app, "NOT_FOUND", "NOT_FOUND", "NOT_FOUND")
    done = last((await ask(db_client, question))[1])
    assert done["answer_type"] == "not_found" and "%" not in done["content"]
