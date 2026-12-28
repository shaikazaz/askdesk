"""SPEC D10: relative dates are resolved with today's date before search and told to the LLM."""

import datetime as dt
import re

import pytest

from app.services.authentication.permissions import Viewer
from app.services.rag.generation.answer import question_notes
from app.services.rag.generation.prompts import answer_messages
from app.services.rag.query.dates import day_pattern, days_pattern, long_date, resolve_dates
from app.services.rag.retrieval.retrieve import Retrieval, retrieve
from app.services.rag.retrieval.search import SearchResult, date_search
from tests.factories import make_workspace
from tests.search_helpers import EMBEDDER, make_doc_with_chunks

MON = dt.date(2026, 11, 2)  # Monday 2 November 2026
SUN = dt.date(2026, 11, 8)


def test_long_date():
    assert long_date(dt.date(2026, 11, 3)) == "Tuesday 3 November 2026"


@pytest.mark.parametrize(
    ("question", "today", "days", "annotated"),
    [
        ("is tomorrow a holiday?", MON, [dt.date(2026, 11, 3)],
         "is tomorrow (Tuesday 3 November 2026) a holiday?"),
        ("Is there class today", MON, [MON], "Is there class today (Monday 2 November 2026)"),
        ("aaj chutti hai?", MON, [MON], "aaj (Monday 2 November 2026) chutti hai?"),
        ("what happened yesterday", MON, [dt.date(2026, 11, 1)], None),
        ("exam day after tomorrow?", MON, [dt.date(2026, 11, 4)],
         "exam day after tomorrow (Wednesday 4 November 2026)?"),
        ("tmrw holiday?", MON, [dt.date(2026, 11, 3)], None),
        ("is there class next Monday?", MON, [dt.date(2026, 11, 9)], None),
        ("is there class next Monday?", SUN, [dt.date(2026, 11, 9)], None),  # the coming one
        ("coming friday", MON, [dt.date(2026, 11, 6)], None),
    ],
)  # fmt: skip
def test_days_are_resolved(question, today, days, annotated):
    hints = resolve_dates(question, today)
    assert hints.days == days
    assert hints.found
    if annotated:
        assert hints.text == annotated


def test_weeks_cover_monday_to_sunday():
    this = resolve_dates("any holiday this week?", dt.date(2026, 10, 1))  # a Thursday
    assert this.days[0] == dt.date(2026, 9, 28) and this.days[-1] == dt.date(2026, 10, 4)
    assert len(this.days) == 7
    assert '"this week" = Monday 28 September 2026 to Sunday 4 October 2026' in this.notes
    following = resolve_dates("exams next week", dt.date(2026, 10, 1))
    assert following.days[0] == dt.date(2026, 10, 5)


def test_months_and_open_ranges_have_notes_but_no_exact_days():
    month = resolve_dates("holidays this month", MON)
    assert month.days == [] and month.notes == ['"this month" = November 2026']
    nxt = resolve_dates("holidays next month", dt.date(2026, 12, 16))
    assert nxt.notes == ['"next month" = January 2027']  # across the year end
    upcoming = resolve_dates("when is the next holiday?", MON)
    assert upcoming.days == []
    assert upcoming.notes == ['"next holiday" = after today, Monday 2 November 2026']


def test_no_dates_no_change():
    hints = resolve_dates("What is the minimum attendance?", MON)
    assert not hints.found and hints.text == "What is the minimum attendance?"
    # 9C2: "kal ... hai" = tomorrow, "kal ... tha" = yesterday; alone it is ambiguous
    assert resolve_dates("kal exam hai?", MON).days == [dt.date(2026, 11, 3)]
    assert resolve_dates("kal exam tha kya?", MON).days == [dt.date(2026, 11, 1)]
    alone = resolve_dates("kal?", MON)
    assert alone.days == [] and "ask the student" in alone.notes[0]


def test_longest_phrase_wins():
    hints = resolve_dates("is there an exam day after tomorrow", MON)
    assert hints.days == [dt.date(2026, 11, 4)] and len(hints.notes) == 1


@pytest.mark.parametrize(
    "text",
    [
        "03.11.2026 Tuesday Holiday",
        "on 3-11-2026",
        "dated 03/11/26",
        "declared a holiday on 03rd November 2026",
        "3 Nov",
        "November 3, 2026",
        "Nov. 3rd",
        "3rd of November",
    ],
)
def test_day_pattern_matches_how_documents_write_dates(text):
    # Postgres ARE \y = word boundary; Python's \b is the same here
    pattern = day_pattern(dt.date(2026, 11, 3)).replace(r"\y", r"\b")
    assert re.search(pattern, text, re.IGNORECASE), text


@pytest.mark.parametrize(
    "text", ["13.11.2026", "3 December", "30 November", "03.11.2025", "23 Nov"]
)
def test_day_pattern_does_not_match_other_days(text):
    pattern = day_pattern(dt.date(2026, 11, 3)).replace(r"\y", r"\b")
    assert not re.search(pattern, text, re.IGNORECASE), text


def test_days_pattern_joins_days():
    assert days_pattern([]) is None
    both = days_pattern([dt.date(2026, 11, 3), dt.date(2026, 11, 4)]).replace(r"\y", r"\b")
    assert re.search(both, "04.11.2026", re.I) and re.search(both, "03.11.2026", re.I)


# --- search ----------------------------------------------------------------------------


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(
        db_session,
        workspace,
        ["The university will remain closed on 03.11.2026 due to Cyclone Murasu."],
        title="Circular 07",
    )
    await make_doc_with_chunks(
        db_session, workspace, ["Mid-term exams start on 10 November 2026."], title="Calendar"
    )
    return workspace


async def test_date_search_finds_the_day_through_the_permission_filter(db_session, ws):
    await make_doc_with_chunks(
        db_session, ws, ["Draft: staff meeting on 3 November 2026."], status="draft"
    )
    viewer = Viewer(workspace_id=ws.id, role="member")
    result = await date_search(db_session, viewer, days_pattern([dt.date(2026, 11, 3)]), limit=10)
    assert [h.chunk.content[:30] for h in result.hits] == ["The university will remain clo"]
    assert result.keyword_mode == "any"  # a date match alone doesn't open the gate
    staff = Viewer(workspace_id=ws.id, role="staff")
    with_drafts = await date_search(
        db_session, staff, days_pattern([dt.date(2026, 11, 3)]), limit=10, preview_drafts=True
    )
    assert len(with_drafts.hits) == 2


async def test_retrieve_uses_the_resolved_day(db_session, settings, ws):
    viewer = Viewer(workspace_id=ws.id, role="member")
    found = await retrieve(
        db_session, viewer, "is tomorrow a holiday?", settings=settings, embedder=EMBEDDER,
        today=MON,
    )  # fmt: skip
    assert found.queries[-1] == "is tomorrow (Tuesday 3 November 2026) a holiday?"
    assert found.result.hits[0].chunk.content.startswith("The university will remain closed")
    assert found.date_notes == ['"tomorrow" = Tuesday 3 November 2026']

    off = settings.model_copy(update={"RELATIVE_DATES": False})
    plain = await retrieve(
        db_session, viewer, "is tomorrow a holiday?", settings=off, embedder=EMBEDDER, today=MON
    )
    assert plain.queries == ["is tomorrow a holiday?"] and plain.date_notes == []


def test_the_llm_is_told_the_dates_and_glossary_meanings():
    found = Retrieval(
        result=SearchResult(hits=[], vector_count=0, keyword_count=0, best_similarity=None),
        weak=False,
        glossary=[("OD", "on-duty")],
        date_notes=['"tomorrow" = Tuesday 3 November 2026'],
    )
    notes = question_notes(found)
    assert notes == [
        '"tomorrow" = Tuesday 3 November 2026 (resolved from today\'s date)',
        '"OD" means "on-duty" (college glossary)',
    ]
    messages = answer_messages(
        workspace_name="CSE", question="Q", sources_text="S", today=MON, version="answer-v3",
        notes=notes,
    )  # fmt: skip
    user = messages[1]["content"]
    assert '- "tomorrow" = Tuesday 3 November 2026' in user and "college glossary" in user
    empty = answer_messages(
        workspace_name="CSE", question="Q", sources_text="S", today=MON, version="answer-v3"
    )
    assert "- none" in empty[1]["content"]
    old = answer_messages(
        workspace_name="CSE", question="Q", sources_text="S", today=MON, version="answer-v2",
        notes=notes,
    )  # fmt: skip
    assert "tomorrow" not in old[1]["content"]  # older prompts have no notes block


# --- 9C2 SE5, SE8 and student phrasings ------------------------------------------------------


@pytest.mark.parametrize(
    "question", ["what is the next step?", "is the HOD coming today?", "coming soon?"]
)
def test_next_or_coming_without_an_event_is_not_a_date(question):
    hints = resolve_dates(question, MON)
    assert not any(n.startswith('"next') or n.startswith('"coming') for n in hints.notes)


def test_this_friday_asked_on_a_friday_is_today():
    friday = dt.date(2026, 11, 6)
    assert resolve_dates("is this Friday a holiday?", friday).days == [friday]
    assert resolve_dates("is next Friday a holiday?", friday).days == [dt.date(2026, 11, 13)]


def test_a_bare_weekday_is_the_coming_one():
    assert resolve_dates("Monday ko chutti hai?", dt.date(2026, 11, 4)).days == [
        dt.date(2026, 11, 9)
    ]
    assert resolve_dates("Monday ko chutti hai?", MON).days == [MON]  # today is Monday


def test_a_day_number_without_a_month_is_the_next_one():
    hints = resolve_dates("is 25th a holiday?", dt.date(2026, 12, 17))
    assert hints.days == [dt.date(2026, 12, 25)]
    assert "say this date in the answer" in hints.notes[0]
    assert resolve_dates("is 5th a holiday?", dt.date(2026, 12, 17)).days == [dt.date(2027, 1, 5)]
    for not_a_day in (
        "When is the 6th convocation?",
        "3rd semester fee",
        "8th-semester fee",
        "25th December",
    ):
        assert not any("the next" in n for n in resolve_dates(not_a_day, MON).notes)


async def test_hyphenated_month_dates_are_searched(db_session):
    # SE8: "29-Oct-2027" was not matched by the date search (a Postgres regex)
    from sqlalchemy import text

    pattern = day_pattern(dt.date(2027, 10, 29))
    hit = await db_session.scalar(
        text("SELECT CAST(:t AS text) ~* :p"), {"t": "DEEPAVALI 29-Oct-2027 FRIDAY", "p": pattern}
    )
    assert hit is True
