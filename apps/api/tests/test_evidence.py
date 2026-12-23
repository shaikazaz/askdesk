"""D83: what code takes from the documents itself (services/evidence.py): the parts a question
asks for, the table rows that fit it, and the same fact dated differently in two documents.
Invented documents only: the rules must work for any college, company or office."""

import datetime as dt
import uuid
from types import SimpleNamespace

import pytest

from app.ingest.parsing import _with_whole_numbers, parse_pdf
from app.services.calculations import asked_sums, unsaid_sums
from app.services.context import Source
from app.services.evidence import (
    cells_of,
    completed,
    current_editions,
    exam_kind_note,
    gather,
    months_asked,
    needs_of,
    unmet,
    without_midterm_dates,
)
from app.services.search import SearchHit
from tests.ask_helpers import all_prompt_text, ask, last, use_llm, use_llms
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.fixture_builder import Grid, Para, build_pdf
from tests.search_helpers import make_doc_with_chunks

HEAD = "S. No.: {n}., Name of the Event: {name}, Organized by: {by}, From - To: {day}, Day: Monday"


def event(n, name, by, day):
    return HEAD.format(n=n, name=name, by=by, day=day)


EVENTS = [
    event(1, "Garden Day", "Office of Green Affairs", "12.12.2026"),
    event(2, "Tree Walk", "Office of Green Affairs", "11.01.2027"),
    event(3, "Robot Contest", "Department of Physics", "12.01.2027"),
    event(4, "Seed Fair", "Office of Green Affairs", "18.02.2027 19.02.2027"),
    event(5, "River Clean-up", "Office of Green Affairs", "01.03.2027"),
]
LIST = "List all events organised by the Office of Green Affairs in January and February 2027."


def paper(title, day, texts, section=None):
    doc = SimpleNamespace(id=uuid.uuid4(), title=title, doc_date=day)
    return doc.id, [
        SearchHit(
            SimpleNamespace(
                id=uuid.uuid4(), content=t, page=i + 1, section=section, is_ocr=False, chunk_index=i
            ),
            doc, 0.0, None, None, None,
        )
        for i, t in enumerate(texts)
    ]  # fmt: skip


def as_sources(hits):
    return {
        n: Source(n, h.chunk.id, h.document.id, h.document.title, "2026-01-01", h.chunk.page,
                  h.chunk.section, False, h.chunk.content, f"[S{n}]")
        for n, h in enumerate(hits, start=1)
    }  # fmt: skip


# --- the parts of a question -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "labels"),
    [
        (
            "Compare regular and arrear exams of both semesters",
            [
                "odd semester, regular",
                "odd semester, arrear",
                "even semester, regular",
                "even semester, arrear",
            ],
        ),
        ("When do classes start in the odd and even semester?", ["odd semester", "even semester"]),
        ("Hostel rules for boys and girls", ["boys", "girls"]),
        ("When do the regular exams start?", []),
        ("What is the fee?", []),
    ],
)
def test_the_parts_a_complete_answer_needs(question, labels):
    assert [n.label for n in needs_of(question)] == labels


def test_a_part_counts_under_its_heading_and_by_the_title_of_its_source():
    needs = needs_of("regular and arrear exams of both semesters")
    _, hits = paper("Revised schedule, odd semester", dt.date(2026, 12, 9), ["a"])
    answer = "Regular exams:\n  - Start: 4 January 2027\n  - End: 19 January 2027 [S1]\n"
    left = [n.label for n in unmet(needs, answer, as_sources(hits))]
    assert left == ["odd semester, arrear", "even semester, regular", "even semester, arrear"]
    # only naming a part is not an answer to it
    assert len(unmet(needs, "I compared odd and even, regular and arrear.", {})) == 4


# --- table rows ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "years", "first", "last_day"),
    [
        ("events in January and February 2027", None, "2027-01-01", "2027-02-28"),
        ("between September and December 2026", None, "2026-09-01", "2026-12-31"),
        ("from September 2026 to April 2027", None, "2026-09-01", "2027-04-30"),
        ("events from November to January 2027", None, "2026-11-01", "2027-01-31"),
        ("events in October", {2026}, "2026-10-01", "2026-10-31"),
        ("events in March", {2026}, "2027-03-01", "2027-03-31"),
    ],
)
def test_the_months_of_a_question(question, years, first, last_day):
    found = months_asked(question, years)
    assert found[0][0].isoformat() == first
    assert found[-1][1].isoformat() == last_day


@pytest.mark.parametrize(
    "question", ["What is on 14 January 2027?", "may I leave early?", "events in October"]
)
def test_a_single_day_or_no_year_names_no_months(question):
    assert months_asked(question, None) == []


def test_rows_are_chosen_by_name_and_month_across_pages():
    key, hits = paper(
        "Calendar AY 2026-27", dt.date(2026, 7, 1), [EVENTS[0], "\n".join(EVENTS[1:])]
    )
    choice = gather(LIST, {key: hits}, years={2026}).rows
    assert choice.complete
    assert [r.name for r in choice.rows] == ["Tree Walk", "Seed Fair"]
    assert choice.rows[1].line(choice.named) == "Seed Fair: 18.02.2027 to 19.02.2027, Monday"


def test_a_topic_code_does_not_understand_is_only_a_suggestion():
    key, hits = paper("Calendar AY 2026-27", dt.date(2026, 7, 1), EVENTS)
    question = LIST.replace("events", "outdoor events with free food")
    choice = gather(question, {key: hits}, years={2026}).rows
    assert choice is not None and not choice.complete  # nothing is added to the answer


def test_a_question_for_one_date_chooses_no_rows():
    key, hits = paper("Calendar AY 2026-27", dt.date(2026, 7, 1), EVENTS)
    assert gather("When is the Tree Walk?", {key: hits}, years={2026}).rows is None


def test_text_with_a_colon_is_not_a_row():
    assert cells_of("Note: bring your card, and a pen") == {}
    assert cells_of(EVENTS[0])["Organized by"] == "Office of Green Affairs"


def test_missing_rows_are_added_with_their_source():
    key, hits = paper("Calendar AY 2026-27", dt.date(2026, 7, 1), EVENTS)
    evidence = gather(LIST, {key: hits}, years={2026})
    text, added = completed("- Tree Walk, 11.01.2027 [S1]", evidence, as_sources(evidence.hits()))
    assert added == ["rows"]
    assert "Seed Fair: 18.02.2027 to 19.02.2027, Monday [S2]" in text
    assert text.count("Tree Walk") == 1
    whole = "- Tree Walk, 11.01.2027 [S1]\n- Seed Fair, 18.02.2027 [S2]"
    assert completed(whole, evidence, as_sources(evidence.hits())) == (whole, [])


@pytest.mark.parametrize(
    ("answer", "left"),
    [
        ("Odd semester:\n- 4 January [S1]\nEven semester:\n- 17 May [S1]", []),
        ("## Odd semester\nStarts 4 January [S1]\n\n## Even semester\nStarts 17 May [S1]", []),
        ("**Odd semester**\nIt starts on 4 January [S1]", ["even semester"]),
        # one heading for both does not make a line about one of them count for the other
        ("Odd and even semester:\n- odd: 4 January [S1]", ["even semester"]),
    ],
)
def test_a_heading_belongs_to_the_lines_under_it(answer, left):
    needs = needs_of("Compare the odd and even semester")
    assert [n.label for n in unmet(needs, answer, {})] == left


MID = "Even Semester\nDetails: Mid-Term Examinations, Date: 15.03.2027 18.03.2027"
END = "Even Semester\nDetails: Window for End-Term Examinations, Date: 17.05.2027 29.05.2027"
REGULAR = "When are the regular exams of the even semester?"


def test_mid_term_dates_are_never_the_regular_exams():
    """Real case own-01 (gpt-oss-20b): the mid-term row was given as the regular exams."""
    (_, hits) = paper("Notice 15", dt.date(2026, 12, 11), [f"{MID}\n{END}"])
    sources = as_sources(hits)
    wrong = "**Even semester, regular**\n\n- 15 March 2027 to 18 March 2027, 4 days [S1]"
    right = "**Odd semester**\n- 4 January 2027 [S1]"
    assert without_midterm_dates(f"{right}\n\n{wrong}", REGULAR, sources).strip() == right
    for fine in (
        "- 17.05.2027 to 29.05.2027 [S1]",
        "- The mid-term exams are on 15.03.2027 [S1]",
        "- Regular exams follow the calendar [S1]",
    ):
        assert without_midterm_dates(fine, REGULAR, sources) == fine
    for question in ("What is on 15 March 2027?", "When are the mid-term and end-term exams?"):
        assert without_midterm_dates(wrong, question, sources) == wrong
    assert "MID-TERM" in exam_kind_note(REGULAR, list(sources.values()))[0]
    assert exam_kind_note("When is the fee due?", list(sources.values())) == []


# --- the same fact, two dates --------------------------------------------------------------------

RESULT = "S. No.: 9., Details: Date of Result Declaration, Date: {}, Day: Monday"
ODD = "Calendar AY 2026-27, odd semester"


def two_papers(first="06.02.2027", second="08.02.2027", title="Amended calendar AY 2026-27"):
    return dict(
        [
            paper(title, dt.date(2026, 12, 22), [RESULT.format(first)], "Odd Semester"),
            paper(
                "Notice 14",
                dt.date(2026, 12, 9),
                [f"Results of the odd semester will be declared on {second}. Please note."],
            ),
        ]
    )


ASK_RESULT = "When is the odd semester result declaration date?"


def test_two_documents_with_two_dates_are_a_difference():
    (found,) = gather(ASK_RESULT, two_papers(), years={2026}).differences
    assert [f.shown for f in found.facts] == ["06.02.2027", "08.02.2027"]  # newest paper first


@pytest.mark.parametrize(
    ("question", "papers"),
    [
        (ASK_RESULT, two_papers(second="06.02.2027")),  # they agree
        ("When is the even semester result declaration date?", two_papers()),
        ("When does the library open?", two_papers()),
        (ASK_RESULT, two_papers(second="08.02.2029")),  # another year
    ],
)
def test_no_difference_is_invented(question, papers):
    assert gather(question, papers, years={2026}).differences == []


def test_an_older_edition_of_the_same_paper_is_no_second_opinion():
    papers = dict(
        [
            paper("Amended Calendar for AY 2026-2027", dt.date(2026, 12, 22),
                  [RESULT.format("06.02.2027")], "Odd Semester"),
            paper("2026-07-02 Calendar AY 2026-27", dt.date(2026, 7, 2),
                  [RESULT.format("05.01.2027")], "Odd Semester"),
        ]
    )  # fmt: skip
    assert gather(ASK_RESULT, papers, years={2026}).differences == []


def test_the_amended_edition_replaces_the_first_one_in_the_ranking():
    _, new = paper("Amended Calendar for AY 2026-2027", dt.date(2026, 12, 22), ["a"])
    _, first = paper("2026-07-02 Calendar AY 2026-27", dt.date(2026, 7, 2), ["b"])
    _, last_year = paper("Calendar AY 2025-26", dt.date(2025, 7, 2), ["c"])
    hits = [*first, *new, *last_year]
    assert current_editions("When do classes start?", hits) == [*new, *last_year]
    # a question about the first edition still reads it
    for question in ("What did the original calendar say?", "What changed in the calendar?"):
        assert current_editions(question, hits) == hits
    # "which one starts earlier" is not about an older edition
    assert len(current_editions("Which semester starts earlier?", hits)) == 2
    assert current_editions("When do classes start?", first) == first  # nothing newer here


def test_the_second_date_is_added_only_to_an_answer_about_that_fact():
    evidence = gather(ASK_RESULT, two_papers(), years={2026})
    sources = as_sources(evidence.hits())
    text, added = completed("Results come on 6 February 2027 [S1].", evidence, sources)
    assert added == ["dates"] and "Notice 14 (9 Dec 2026): 08.02.2027 [S2]" in text
    other = "Classes start on 3 August 2026 [S1]."
    assert completed(other, evidence, sources) == (other, [])


# --- sums with the student's own numbers ----------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "sums"),
    [
        (
            "Odd has 96 working days and even has 91. Give the combined total and the difference.",
            ["96 + 91 = 187", "96 - 91 = 5"],
        ),
        ("What is the average of 10, 15 and 20?", ["(10 + 15 + 20) / 3 = 15"]),
        ("Total of Rs. 1,250.50 and Rs. 2,000", ["1,250.50 + 2,000 = 3,250.50"]),
        ("Difference between circular 14 and circular 15?", []),
        ("What is the total fee for 2026-27?", []),
        ("How many days between 4 January 2027 and 19 January 2027 in total?", []),
    ],
)
def test_sums_the_question_asks_for(question, sums):
    assert asked_sums(question) == sums


def test_only_results_the_answer_does_not_say_are_added():
    sums = ["96 + 91 = 187", "96 - 91 = 5"]
    assert unsaid_sums(sums, "The difference is 5 days.") == ["96 + 91 = 187"]
    assert unsaid_sums(sums, "187 in total, 5 more") == []


# --- tables over several pages (ingest/parsing.py) ------------------------------------------------


def grid(rows):
    return Grid(rows)


PAGE_1 = [["No.", "Event", "Office", "Date"], ["1.", "Garden Day", "Green Office", "12.12.2026"]]
PAGE_2 = [
    ["2.", "Tree Walk", "Green Office", "11.01.2027"],
    ["3.", "Fair", "Physics", "12.01.2027"],
]


def rows_of(*pages):
    parsed = parse_pdf(build_pdf([[Para("Events", size=18, bold=True), grid(pages[0])],
                                  *[[grid(p)] for p in pages[1:]]]))  # fmt: skip
    return [b.text for b in parsed.blocks if b.is_table_row]


def test_a_table_that_goes_on_keeps_its_column_names():
    assert rows_of(PAGE_1, PAGE_2, [["4.", "Run", "Sports", "01.02.2027"], PAGE_2[1]])[1:4] == [
        "No.: 2., Event: Tree Walk, Office: Green Office, Date: 11.01.2027",
        "No.: 3., Event: Fair, Office: Physics, Date: 12.01.2027",
        "No.: 4., Event: Run, Office: Sports, Date: 01.02.2027",
    ]


@pytest.mark.parametrize(
    "header", [["No.", "Meeting", "Chair", "Date"], ["Item", "2024", "2025", "2026"]]
)
def test_a_new_table_with_its_own_names_keeps_them(header):
    rows = rows_of(PAGE_1, [header, ["1.", "Senate", "Dean", "03.03.2027"]])
    assert rows[1].startswith(f"{header[0]}: 1., {header[1]}: Senate")


def test_a_dot_that_fell_into_the_next_cell_goes_back():
    assert _with_whole_numbers(["101", ". Expo", "Hall"]) == ["101.", " Expo", "Hall"]
    assert _with_whole_numbers(["101", "Expo at 5. Hall", None]) == ["101", "Expo at 5. Hall", None]


# --- the whole way: POST /ask ---------------------------------------------------------------------


@pytest.fixture
async def workspace(db_session):
    return await make_workspace(db_session, name="Office")


@pytest.fixture
def sign_in(db_client, db_session, settings, workspace):
    async def member() -> None:
        user = await make_active_user(db_session, workspace)
        await log_in(db_client, db_session, settings, user)

    return member


@pytest.fixture
async def member(settings, db_session, workspace, sign_in, monkeypatch):
    """The way with an AI; without one: tests/test_plan.py (D86)."""
    monkeypatch.setattr(settings, "ANSWER_BY_CODE", False)
    await make_doc_with_chunks(db_session, workspace, EVENTS, title="Calendar AY 2026-27")
    await sign_in()


async def test_a_list_is_answered_by_code_when_the_ai_finds_nothing(app, db_client, member):
    llm = use_llm(app, "NOT_FOUND", "NOT_FOUND")
    _, events = await ask(db_client, LIST)
    done = last(events)
    assert done["answer_type"] == "answer" and done["checks"]["by_code"] == ["rows"]
    assert "Tree Walk: 11.01.2027" in done["content"] and "Seed Fair" in done["content"]
    assert "Robot Contest" not in done["content"] and "Garden Day" not in done["content"]
    assert len(done["citations"]) == 2
    assert "AskDesk chose the 2 table rows" in all_prompt_text(llm)


async def test_a_list_the_ai_cuts_short_is_completed(app, db_client, member):
    use_llm(app, "- Tree Walk, 11.01.2027 [S1]")
    _, events = await ask(db_client, LIST)
    assert "Seed Fair: 18.02.2027 to 19.02.2027" in last(events)["content"]


async def test_the_facts_survive_an_ai_outage(app, db_client, member):
    from app.providers.fakes import FakeLLM

    use_llms(app, FakeLLM([], provider="ollama", model="x", fail_times=9))
    _, events = await ask(db_client, LIST)
    assert last(events)["answer_type"] == "answer" and "Tree Walk" in last(events)["content"]


@pytest.mark.parametrize("change", [{"visibility": "staff"}, {"status": "draft"}])
async def test_rows_of_a_hidden_document_never_reach_a_member(
    app, db_client, db_session, workspace, sign_in, change
):
    await make_doc_with_chunks(db_session, workspace, EVENTS, title="Calendar AY 2026-27", **change)
    await sign_in()
    use_llm(app, "NOT_FOUND")
    _, events = await ask(db_client, LIST)
    assert last(events)["answer_type"] == "not_found"
    assert "Tree Walk" not in str(events)


async def test_a_missing_part_makes_the_answer_partial(
    app, db_client, db_session, workspace, sign_in
):
    text = "Odd semester regular exams start on 04.01.2027."
    await make_doc_with_chunks(db_session, workspace, [text], title="Exam notice AY 2026-27")
    await sign_in()
    use_llm(app, "The odd semester regular exams start on 04.01.2027 [S1].")
    _, events = await ask(db_client, "When do the odd and even semester regular exams start?")
    done = last(events)
    assert done["partial"] is True
    assert "I found nothing I could check about: even semester." in done["content"]


async def test_the_sum_is_always_said(app, db_client, db_session, workspace, sign_in):
    text = "Working days: the odd semester has 96 and the even semester has 91."
    await make_doc_with_chunks(db_session, workspace, [text], title="Working days AY 2026-27")
    await sign_in()
    use_llm(app, "The odd semester has 96 and the even semester has 91 working days [S1].")
    question = "The odd semester has 96 working days and the even semester 91. Give the total."
    _, events = await ask(db_client, question)
    assert "96 + 91 = 187" in last(events)["content"]


async def test_half_an_answer_made_by_code_says_what_is_missing(
    app, db_client, db_session, workspace, sign_in
):
    """Real case own-10: the AI's limit was used up; code knew the dates of one semester only."""
    for title, day in (("Amended calendar AY 2026-27", "06.02.2027"), ("Notice 14", "08.02.2027")):
        row = f"Odd Semester - AY 2026-27\n{RESULT.format(day)}"
        await make_doc_with_chunks(db_session, workspace, [row], title=title)
    await sign_in()
    use_llm(app, "NOT_FOUND", "NOT_FOUND")
    _, events = await ask(db_client, "Give the date of result declaration of both semesters.")
    done = last(events)
    assert done["checks"]["by_code"] == ["dates"] and done["partial"] is True
    assert "06.02.2027" in done["content"] and "08.02.2027" in done["content"]
    assert "I found nothing I could check about: even semester." in done["content"]


async def test_a_mid_term_date_is_asked_again(app, db_client, db_session, workspace, sign_in):
    text = f"Regular exams of the even semester\n{MID}\n{END}"
    await make_doc_with_chunks(db_session, workspace, [text], title="Notice AY 2026-27")
    await sign_in()
    llm = use_llm(app, "The regular exams are 15.03.2027 to 18.03.2027 [S1].")
    _, events = await ask(db_client, REGULAR)
    assert "15.03.2027" not in last(events)["content"]
    assert "MID-TERM" in all_prompt_text(llm)
