"""D87: a question with four facts gets four facts, however it is worded and whatever the AI
writes. The owner's question of 24 Dec 2026 ("... Give the exact starting and ending dates.")
got one of its four date ranges, though all four stood in the table rows:

- the planner took "starting" and "ending dates" for two more facts and gave up;
- a cell named word for word in the question ("Examination Registration") chose its own rows,
  and nothing pointed the AI to the other facts;
- nothing compared the AI's answer with the facts code had already found.

Invented documents; the random ones are real PDF bytes."""

import datetime as dt
import random
from types import SimpleNamespace

import pytest

from app.ingest.chunking import chunk_blocks
from app.ingest.parsing import parse_pdf
from app.services.context import build_context
from app.services.datecheck import with_right_weekdays
from app.services.evidence import completed, gather, without_mixed_rows
from app.services.search import SearchHit
from tests.ask_helpers import all_prompt_text, ask, last, use_llm
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_workspace
from tests.fixture_builder import Grid, Para, build_pdf
from tests.search_helpers import make_doc_with_chunks
from tests.test_evidence import paper


def task(name, day, weekday):
    return f"Task: {name}, Date: {day}, Day: {weekday}"


ODD = "\n".join([
    "Odd Semester - 2031-32",
    task("Commencement of Training", "04.08.2031", "Monday"),
    task("Window for Tool Survey", "27.10.2031 04.11.2031", "Monday Tuesday"),
    task("Locker Registration", "28.10.2031 05.11.2031", "Tuesday Wednesday"),
    task("Last Day of Training", "24.11.2031", "Monday"),
])  # fmt: skip
EVEN = "\n".join([
    "Even Semester - 2031-32",
    task("Commencement of Training", "02.02.2032", "Monday"),
    task("Window for Tool Survey", "19.04.2032 30.04.2032", "Monday Friday"),
    task("Locker Registration", "21.04.2032 30.04.2032", "Wednesday Friday"),
    task("Last Day of Training", "17.05.2032", "Monday"),
])  # fmt: skip
RANGES = (
    "27.10.2031 to 04.11.2031",
    "28.10.2031 to 05.11.2031",
    "19.04.2032 to 30.04.2032",
    "21.04.2032 to 30.04.2032",
)
COMPARE = "Compare the tool survey window and locker registration period for both semesters."
QUESTION = f"{COMPARE} Give the exact starting and ending dates."


def found(question, *texts):
    pieces = dict([paper("Plant Calendar 2031-32", dt.date(2031, 7, 1), texts or (ODD, EVEN))])
    return gather(question, pieces, years=None, also=[question])


def sources_of(evidence):
    return build_context(evidence.hits(), budget=10**6).by_number()


# --- the planner: how a fact is to be given is no fact ------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        COMPARE,
        QUESTION,
        f"{COMPARE} Mention the opening and closing dates.",
        f"{COMPARE} Present the result in a table with page numbers.",
        "What are the start and end dates of the tool survey and locker registration in both "
        "semesters?",
        "List the tool survey window and the locker registration period, with start and end "
        "dates, for odd and even semester",
    ],
)
def test_every_wording_finds_the_same_four_facts(question):
    evidence = found(question)
    assert evidence.plan.missing == []
    assert evidence.direct
    text, _ = completed("", evidence, sources_of(evidence))
    assert all(r in text for r in RANGES)
    assert text.count("\n- ") == 4


def test_start_and_end_can_be_two_rows():
    evidence = found("When does the training start and end in the odd semester?")
    text, _ = completed("", evidence, sources_of(evidence))
    assert "04.08.2031" in text and "24.11.2031" in text and "2032" not in text


def test_one_end_alone_is_not_a_complete_answer():
    only_start = ODD.replace("Last Day of Training", "Roof Inspection")
    evidence = found("When does the training start and end in the odd semester?", only_start)
    assert not evidence.direct
    assert evidence.plan.missing


def test_a_fact_that_is_not_there_is_named_and_the_others_stay():
    evidence = found(
        "Give the starting and ending dates of locker registration and canteen booking in both "
        "semesters."
    )
    assert not evidence.direct
    assert len(evidence.plan.missing) == 2
    assert all(m.startswith("canteen booking") for m in evidence.plan.missing)
    fields = evidence.fields()
    assert [bool(f["found"]) for f in fields] == [True, True, False, False]


def test_a_cell_named_in_the_question_does_not_hide_the_other_facts():
    """ "Locker Registration" is a cell value word for word: its rows used to be all the AI got."""
    evidence = found(f"{COMPARE} Which one is longer?")
    assert not evidence.direct
    read = "\n".join(h.chunk.content for h in evidence.hits())
    for day in ("27.10.2031", "28.10.2031", "19.04.2032", "21.04.2032"):
        assert day in read
    told = " ".join(evidence.notes(list(sources_of(evidence).values())))
    assert all(r in told for r in RANGES)


# --- the answer: rows and weekdays --------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "wrong"),
    [
        ("Odd semester: locker registration: 28 October to 5 November 2031 [S1]", False),
        ("Odd semester: locker registration opens on 28 October 2031 [S1]", False),
        ("Odd semester: locker registration: 27 October to 5 November 2031 [S1]", True),  # half
        ("Odd semester: locker registration: 27 October to 4 November 2031 [S1]", True),  # above
        ("Even semester: locker registration: 28 October to 5 November 2031 [S1]", True),  # odd's
        ("Locker registration must be done before training ends on 24 November 2031 [S1]", False),
        ("Both the tool survey and the locker registration end by 5 November 2031 [S1]", False),
    ],
)
def test_dates_of_a_neighbouring_row_are_removed(line, wrong):
    evidence = found(f"{COMPARE} Which one is longer?")
    text, removed = without_mixed_rows(line, evidence.plan, sources_of(evidence))
    assert removed == ([line] if wrong else [])
    assert text == ("" if wrong else line)


ROW = task("Locker Registration", "28.10.2031 05.11.2031", "Tuesday Wednesday")


@pytest.mark.parametrize(
    ("written", "right"),
    [
        (
            "28 October (Monday) to 5 November 2031 (Sunday)",
            "28 October (Tuesday) to 5 November 2031 (Wednesday)",
        ),
        (
            "28.10.2031 to 05.11.2031, Monday to Friday",
            "28.10.2031 to 05.11.2031, Tuesday to Wednesday",
        ),
        (
            "Friday, 28 October 2031 to Monday, 5 November 2031",
            "Tuesday, 28 October 2031 to Wednesday, 5 November 2031",
        ),
        ("28 October 2031 (Tuesday)", "28 October 2031 (Tuesday)"),
        # a timetable, not the weekdays of the two dates
        (
            "Training: Monday to Friday, 4 August 2031 to 24 November 2031",
            "Training: Monday to Friday, 4 August 2031 to 24 November 2031",
        ),
        (
            "Open 4 August 2031 to 24 November 2031, Monday to Friday",
            "Open 4 August 2031 to 24 November 2031, Monday to Friday",
        ),
    ],
)
def test_weekdays_come_from_the_calendar_also_in_ranges(written, right):
    assert with_right_weekdays(written, [ROW]) == right


def test_a_weekday_the_document_prints_wrongly_stays_as_printed():
    source = task("Locker Registration", "28.10.2031 05.11.2031", "Friday Wednesday")
    line = "28.10.2031 to 05.11.2031, Friday to Wednesday"
    assert with_right_weekdays(line, [source]) == line


# --- the whole way through the API, with a weak AI ----------------------------------------------


@pytest.fixture
async def staff(db_client, db_session, settings):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [ODD, EVEN], title="Plant Calendar")
    user = await make_active_user(db_session, workspace, role="staff", two_factor=True)
    await log_in(db_client, db_session, settings, user)
    return workspace


async def check(client, question):
    out = await client.post("/debug/ask", json={"question": question}, headers=csrf(client))
    assert out.status_code == 200
    return out.json()


async def test_the_owners_question_needs_no_ai(app, db_client, staff):
    llm = use_llm(app, "never asked [S1].")
    _, events = await ask(db_client, QUESTION)
    data = last(events)
    assert llm.calls == []
    assert data["status"] == "COMPLETE"
    assert all(r in data["content"] for r in RANGES)


JUDGE = f"{COMPARE} Which one is longer, and why?"


@pytest.mark.parametrize(
    "reply",
    [
        "NOT_FOUND",
        "Locker registration is open in April.",  # no source
        "Locker registration costs 999 [S1].",  # not in the source
        "Even semester: locker registration: 21 April 2032 to 30 April 2032 [S2].",
        "Odd semester: locker registration: 27 October to 5 November 2031 [S1].",  # two rows
        "Odd semester: tool survey: 27 October to 4 November 2031 [S1].\n\n"
        "Not in the documents: the locker registration.",
    ],
)
async def test_no_reply_of_the_ai_can_lose_a_found_fact(app, db_client, staff, reply):
    """The same facts from a strong and from a weak model: the provider makes no difference."""
    llm = use_llm(app, reply, reply)
    out = await check(db_client, JUDGE)
    assert all(r in all_prompt_text(llm) for r in RANGES)
    answer = out["answer"]
    for first in ("27", "28"):
        assert f"{first}.10.2031" in answer or f"{first} October" in answer
    assert "19.04.2032" in answer
    assert "21.04.2032" in answer or "21 April 2032" in answer
    assert "27 October to 5 November" not in answer
    assert "Not in the documents" not in answer
    assert out["status"] == "PARTIAL"  # nobody said which one is longer
    assert "Which one is longer, and why" in answer


async def test_a_full_answer_of_the_ai_stays_as_it_is(app, db_client, staff):
    reply = (
        "Odd semester:\n- Tool survey: 27.10.2031 to 04.11.2031 [S1]\n"
        "- Locker registration: 28.10.2031 to 05.11.2031 [S1]\n\n"
        "Even semester:\n- Tool survey: 19.04.2032 to 30.04.2032 [S2]\n"
        "- Locker registration: 21.04.2032 to 30.04.2032 [S2]\n\n"
        "The even tool survey is longer: 19.04.2032 to 30.04.2032 is 12 days [S2]."
    )
    use_llm(app, reply)
    out = await check(db_client, JUDGE)
    assert out["answer"] == reply
    assert out["status"] == "COMPLETE"


async def test_the_trace_keeps_every_reply_with_its_sources(app, db_client, staff):
    use_llm(app, "Odd semester: locker registration: 27 October to 5 November 2031 [S1].")
    out = await check(db_client, JUDGE)
    assert out["trace_id"]
    first = out["attempts"][0]
    assert first["raw_answer"].startswith("Odd semester: locker registration: 27 October")
    assert first["removed"][0]["reason"] == "dates_of_another_row"
    assert "28.10.2031" in first["context"]
    assert first["sources"][0]["page"] == 1
    assert "Which one is longer" in out["evidence"]["route"]
    assert [bool(f["found"]) for f in out["evidence"]["fields"]] == [True] * 4 + [False]


async def test_found_facts_open_the_weak_search_gate(app, db_client, staff, monkeypatch, settings):
    monkeypatch.setattr(settings, "SEARCH_MIN_SIMILARITY", 1.0)
    monkeypatch.setattr(settings, "SEARCH_MIN_SIMILARITY_ANY", 1.0)
    use_llm(app, "NOT_FOUND", "NOT_FOUND")
    assert "27.10.2031" in (await check(db_client, JUDGE))["answer"]


# --- unseen PDFs of other worlds ----------------------------------------------------------------

WORLDS = [
    (
        "Harbour Works Plan",
        ["Crane inspection", "Dock painting", "Pilot licensing", "Diver course"],
    ),
    ("Clinic Service Plan", ["Vaccine stocktake", "Scanner upgrade", "Nurse rota", "Linen audit"]),
    ("Lease Milestones", ["Tenant handover", "Boiler warranty", "Rent review", "Garden works"]),
    ("Grant Report Schedule", ["Budget audit", "Partner visit", "Data upload", "Peer review"]),
]


@pytest.mark.parametrize("seed", range(40))
def test_two_ranges_of_an_unseen_pdf(seed):
    r = random.Random(1000 + seed)  # noqa: S311
    title, names = r.choice(WORLDS)
    names = r.sample(names, 4)
    day, rows = dt.date(r.randint(2024, 2033), r.randint(1, 9), r.randint(1, 28)), []
    printed = {}
    for name in names:
        end = day + dt.timedelta(days=r.randint(2, 25))
        printed[name] = (f"{day:%d.%m.%Y}", f"{end:%d.%m.%Y}")
        rows.append([name, " ".join(printed[name]), f"{day:%A} {end:%A}"])
        day += dt.timedelta(days=r.randint(1, 9))  # the ranges overlap, like the real ones
    head = r.choice([("Work", "Dates", "Days"), ("Item", "When", "Weekday")])
    grid = {"col_width": 170, "size": 8}
    cut = r.randint(1, 3)
    pages = [
        [Para(title, 16, bold=True), Grid([list(head), *rows[:cut]], **grid)],
        [Grid([list(head), *rows[cut:]], **grid)],
    ]
    doc = SimpleNamespace(id=title, title=title, doc_date=None)
    hits = [
        SearchHit(
            SimpleNamespace(
                id=i, content=c.content, page=c.page, section=c.section, is_ocr=False, chunk_index=i
            ),
            doc, 0.0, None, None, None,
        )
        for i, c in enumerate(chunk_blocks(parse_pdf(build_pdf(pages)).blocks))
    ]  # fmt: skip
    a, b = r.sample(names, 2)
    question = r.choice([
        f"Compare the {a.lower()} window and {b.lower()} period. Give the exact starting and "
        "ending dates.",
        f"What are the start and end dates of the {a.lower()} and the {b.lower()}?",
        f"List the {a.lower()} and {b.lower()} dates. Mention the opening and closing dates.",
    ])  # fmt: skip
    evidence = gather(question, {title: hits}, years=None, also=[question])
    assert evidence.direct, (question, evidence.plan and evidence.plan.missing)
    text, _ = completed("", evidence, sources_of(evidence))
    for name in names:
        assert (" to ".join(printed[name]) in text) == (name in (a, b))
