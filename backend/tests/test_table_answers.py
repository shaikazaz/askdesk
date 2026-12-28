"""D103: what Python adds to an answer or answers alone (rag/generation/table_answers.py).
The document is invented; the AI is a fake with fixed replies."""

import datetime as dt

import pytest

from app.providers.base import LLMError
from app.services.rag.generation.table_answers import asks_duration, forgotten_duration
from tests.ask_helpers import ask, last, names, shown_text, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_document, make_workspace
from tests.search_helpers import add_chunk

EVENTS = """Event: Robot Fair, Department: Department of Physics, Date: 03.03.2031 04.03.2031
Event: Poster Day, Department: Department of Botany, Date: 05.03.2031, Day: Wednesday
Event: Guest Talk, Department: Department of Physics, Date: 05.03.2031 06.03.2031
Event: Music Night, Department: Department of Botany, Date: 12.04.2031, Day: Friday
Event: Old Coin Show, Department: Department of History, Date: 20.05.2031 10.05.2031
Event: Alumni Walk, Department: Department of History, Date: 31.06.2031
Event: Hill Camp, Department: Department of History, Date: July 2031 (Provisional)
Event: Summer Break, Department: Office of the Dean, Date: 01.06.2031 30.06.2031"""
EVENTS += """
Event: Tree Walk (Provisional), Department: Department of History, Date: 07.08.2031, Day: Thursday
Event: Stone Fair, Department: Department of Geology, Date: 09.09.2031, Day: Tuesday
Event: Winter Expo, Department: Department of Geology, Date: 30.12.2031 02.01.2032
Event: Ice Talk, Department: Department of Geology, Date: 20.01.2032, Day: Tuesday"""
COUNCIL = """Meeting: First Council Meeting, Date: 02.02.2031, Day: Sunday
Meeting: Second Council Meeting, Date: 09.02.2031, Day: Sunday
Meeting: Third Council Meeting, Date: 16.02.2031, Day: Sunday"""
DAYS = """Day: Mon, May-31: 3, June-31: 4, Total Days: 7
Day: Tue, May-31: 4, June-31: 4, Total Days: 8
Day: Total, May-31: 6, June-31: 8, Total Days: 15"""


async def add_table(db, document, index, page, title, columns, text) -> None:
    await add_chunk(db, document, f"{title}\n{text}", index=index, page=page, section=title)
    for i, line in enumerate(text.splitlines(), start=1):
        row = await add_chunk(db, document, line, index=index * 100 + i, page=page, section=title)
        row.embed_text = f"Year plan \u00b7 {title}\nTable columns: {columns}\n{line}"


@pytest.fixture
async def student(app, db_client, db_session, settings):
    app.state.settings = app.state.settings.model_copy(update={"SEARCH_MIN_SIMILARITY": 0.0})
    workspace = await make_workspace(db_session)
    plan = await make_document(
        db_session, workspace, title="Year plan", status="published", doc_date=dt.date(2031, 1, 5)
    )
    await add_table(db_session, plan, 1, 4, "Events 2031", "Event, Department, Date, Day", EVENTS)
    await add_table(db_session, plan, 2, 9, "Days", "Day, May-31, June-31, Total Days", DAYS)
    title = "Council Meetings (Provisional) 2031"
    await add_table(db_session, plan, 3, 12, title, "Meeting, Date, Day", COUNCIL)
    await db_session.flush()
    await log_in(db_client, db_session, settings, await make_active_user(db_session, workspace))


BETWEEN = "Which events of the year plan are between 3 March and 6 March 2031?"


async def test_an_event_the_ai_forgot_is_added(app, db_client, student):
    use_llm(app, "- Robot Fair: 3 to 4 March 2031 [S1]\n- Guest Talk: 5 to 6 March 2031 [S1]")
    _, events = await ask(db_client, BETWEEN)
    text = last(events)["content"]
    lines = text.splitlines()  # in its place, between the other two, with its page
    assert (
        lines[1] == "- Poster Day \u2013 Department of Botany \u2013 05.03.2031 \u2013 page 4 [S1]"
    )
    assert len(lines) == 3
    assert text.count("Robot Fair") == text.count("Guest Talk") == 1
    assert "Music Night" not in text


async def test_a_complete_list_stays_as_it_is(app, db_client, student):
    reply = (
        "- Robot Fair: 3 to 4 March 2031 [S1]\n- Poster Day: 5 March 2031 [S1]\n"
        "- Guest Talk: 5 to 6 March 2031 [S1]"
    )
    use_llm(app, reply)
    assert last((await ask(db_client, BETWEEN))[1])["content"] == reply


async def test_an_event_under_the_wrong_department_is_put_right(app, db_client, student):
    use_llm(
        app,
        "**Department of Physics** [S1]\n- Robot Fair: 3 to 4 March 2031 [S1]\n"
        "- Poster Day: 5 March 2031 [S1]\n- Guest Talk: 5 to 6 March 2031 [S1]",
    )
    text = last((await ask(db_client, BETWEEN))[1])["content"]
    assert "- Poster Day: 5 March" not in text
    assert "Poster Day \u2013 Department of Botany" in text


async def test_the_rows_are_shown_when_the_ai_has_no_usable_answer(app, db_client, student):
    use_llm(app, "- Robot Fair: 9 March 2031 [S1]")  # a wrong date
    done = last((await ask(db_client, BETWEEN))[1])
    assert done["answer_type"] == "answer" and "9 March" not in done["content"]
    assert all(x in done["content"] for x in ("Robot Fair", "Poster Day", "Guest Talk"))
    use_llm(app, "", error=LLMError("down"))
    done = last((await ask(db_client, BETWEEN))[1])
    assert done["answer_type"] == "answer" and "Poster Day" in done["content"]


async def test_wrong_dates_are_found_without_the_ai(app, db_client, student):
    llm = use_llm(app, "never used")
    _, events = await ask(
        db_client, "Identify all date or weekday inconsistencies in the year plan"
    )
    text = last(events)["content"]
    assert llm.calls == [] and "citation" not in names(events[:1])
    assert "20.05.2031 to 10.05.2031" in text and "ends before it starts" in text
    assert "31.06.2031 is printed, but June has only 30 days" in text
    assert "12.04.2031 is printed as Friday, but it is a Saturday" in text
    assert "add up to 14, but the printed total is 15 (the rows above it do add up to 15)" in text
    assert "Robot Fair" not in text and "Poster Day" not in text
    assert {c["page"] for c in last(events)["citations"]} == {4, 9}
    assert shown_text(events) == text


@pytest.mark.parametrize(
    "question",
    ["What happens if I enter a wrong date in the exam form?", "When is the Robot Fair?"],
)
async def test_other_questions_about_dates_go_to_the_ai(app, db_client, student, question):
    llm = use_llm(app, "NOT_FOUND")
    await ask(db_client, question)
    assert len(llm.calls) == 1


async def test_days_between_two_dates_without_the_ai(app, db_client, student):
    llm = use_llm(app, "never used")
    question = "Calculate the duration of the summer break from 1 June 2031 to 30 June 2031."
    text = last((await ask(db_client, question))[1])["content"]
    assert llm.calls == []
    assert "Summer Break \u2013 Office of the Dean \u2013 01.06.2031 to 30.06.2031" in text
    assert "Calculated by AskDesk" in text and "30 calendar days, counting both dates" in text


async def test_a_duration_the_ai_forgot_or_wrote_without_a_source(app, db_client, student):
    question = "How many calendar days is the summer break? Give its first and last day."
    dates = "- The summer break is from 01.06.2031 to 30.06.2031 [S1]."
    use_llm(app, f"{dates}\n- Total duration: 45 calendar days")
    text = last((await ask(db_client, question))[1])["content"]
    assert "45" not in text and "30 calendar days, counting both dates" in text
    use_llm(app, f"{dates}\n- Duration: {{{{days: 2031-06-01, 2031-06-30}}}}")
    text = last((await ask(db_client, question))[1])["content"]
    assert "29 days (30 counting both dates) [S1]" in text and "Calculated by" not in text


async def test_entries_with_a_label_and_their_pages(app, db_client, student):
    use_llm(app, "- Hill Camp: July 2031, page 4 [S1]")
    done = last((await ask(db_client, "Find all entries of the year plan marked provisional"))[1])
    text = done["content"]
    assert "- Hill Camp: July 2031, page 4 [S1]" in text and text.count("Hill Camp") == 1


async def test_a_label_in_a_title_gives_every_row_of_that_table(app, db_client, student):
    """D104: the AI names the table once; code writes its rows, each with date and page."""
    use_llm(
        app,
        "- Hill Camp (Provisional): July 2031, page 4 [S1]\n"
        '- The whole table "Council Meetings (Provisional)" [S2]',
    )
    question = "Find every entry of the year plan marked provisional"
    text = last((await ask(db_client, question))[1])["content"]
    for name, day in (("First", "02.02.2031"), ("Second", "09.02.2031"), ("Third", "16.02.2031")):
        line = f"- {name} Council Meeting \u2013 {day} \u2013 page 12"
        assert text.count(line) == 1
    assert text.count("Hill Camp") == 1 and "Robot Fair" not in text
    assert "**Council Meetings (Provisional) 2031**" in text


async def test_a_labelled_event_beside_a_labelled_table_is_kept(app, db_client, student):
    """D104: "(Provisional)" in the line is no claim about "Council Meetings (Provisional)"."""
    line = "- Tree Walk (Provisional) \u2013 07.08.2031, page 4 [S1]"
    use_llm(app, line)
    question = "Find every entry of the year plan marked provisional"
    done = last((await ask(db_client, question))[1])
    assert line in done["content"] and done["checks"]["dropped_ungrounded"] == 0


async def test_an_event_belongs_to_the_month_it_starts_in(app, db_client, student):
    use_llm(app, "- Winter Expo: 30 December 2031 to 2 January 2032 [S1]")
    question = (
        "List all Department of Geology events from August through December 2031. Include events "
        "that begin in December even if they continue into January 2032."
    )
    text = last((await ask(db_client, question))[1])["content"]
    assert "Stone Fair" in text and "Winter Expo" in text and "Ice Talk" not in text
    assert text.index("Stone Fair") < text.index("Winter Expo")


async def test_a_source_without_brackets_loses_no_line(app, db_client, student):
    use_llm(app, "- Robot Fair: 3 March 2031 \u2013 S1\n- Music Night: 12 April 2031 (S1)")
    done = last((await ask(db_client, "When are the Robot Fair and the Music Night?"))[1])
    assert "Robot Fair: 3 March 2031" in done["content"] and "Music Night" in done["content"]
    assert done["checks"]["dropped_uncited"] == 0


def test_which_questions_ask_for_a_number_of_days():
    assert asks_duration("How many days is the break?") and asks_duration("What is its duration?")
    assert not asks_duration("How many working days are in May?")
    three = "1.3.2031, 2.3.2031 and 5.3.2031 [S1]"
    assert forgotten_duration("How long is it?", three) == ""
