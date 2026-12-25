"""D94: questions about one day answered by code, the rule in the documents' own words, and
answers about another year, name or branch. All documents are invented."""

import datetime as dt
import uuid
from types import SimpleNamespace

import pytest

from app.providers.fakes import DEFAULT_FAKE_ANSWER, FakeLLM
from app.services.calculations import asked_sums
from app.services.grounding import ground_answer
from app.services.holidays import asked_about, day_plan
from app.services.plan import Plan, _fact_of, other_dates, own_branch_first
from app.services.quoted_rule import right_ending, rule_for, second_way
from app.services.rewrite import keeps_the_question
from app.services.rows import rows_of
from app.services.search import SearchHit
from app.services.verdict import other_year
from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks
from tests.test_grounding import src

TODAY = dt.date(2026, 12, 17)  # a Thursday


def hit(content, title="Notice", issued="2026-06-01", section=None):
    document = SimpleNamespace(id=uuid.uuid4(), title=title, doc_date=dt.date.fromisoformat(issued))
    chunk = SimpleNamespace(id=uuid.uuid4(), content=content, page=1, section=section)
    return SearchHit(chunk, document, 0.0, None, None, None)


LIST = hit(
    "1 LAMP DAY 25-12-2026 FRIDAY\n2 KITE DAY 14-01-2027 THURSDAY\n3 RIVER DAY 08-04-2027 THURSDAY",
    title="List of Holidays",
)


def told(question, *hits, today=TODAY):
    asked = asked_about(question, today)
    plan = day_plan(asked, hits) if asked else None
    return plan and [f.text for f in plan.facts]


# --- one day ------------------------------------------------------------------------------


def test_the_next_holiday_comes_after_today():
    assert told("when is the next holiday?", LIST) == [
        "The next holiday is Lamp Day, 25 December 2026 (Friday)"
    ]
    assert told("when is the next holiday?", LIST, today=dt.date(2026, 12, 25)) == [
        "The next holiday is Kite Day, 14 January 2027 (Thursday)"
    ]


@pytest.mark.parametrize(
    ("question", "day"),
    [
        ("is 25th a holiday?", dt.date(2026, 12, 25)),
        ("is 14th a holiday?", dt.date(2027, 1, 14)),
        ("Is 14 January a holiday?", dt.date(2027, 1, 14)),
        ("Is 14-01-2027 a holiday?", dt.date(2027, 1, 14)),
        ("kal college hai?", dt.date(2026, 12, 18)),
        ("Monday ko chutti hai?", dt.date(2026, 12, 21)),
        ("Are there exams on 14 January 2027?", dt.date(2027, 1, 14)),
    ],
)
def test_the_day_a_question_means(question, day):
    assert asked_about(question, TODAY).first == day


@pytest.mark.parametrize(
    "question",
    [
        "why was 3 November a holiday?",
        "kal chutti thi?",
        "Is the 14th or the 15th a holiday?",  # two days
        "Is there an exam in the 5th semester?",
        "When do the exams start?",
        "What is the fee on 14 January 2027?",
    ],
)
def test_other_questions_are_left_alone(question):
    assert asked_about(question, TODAY) is None


def test_no_holiday_found_is_no_proof_that_the_college_is_open():
    assert told("Is 18 December 2026 a holiday?", LIST) is None


def test_a_newer_notice_decides_and_an_unclear_one_stops_code():
    makes = hit(
        "Because of the storm, 18th December 2026\n(Friday) is declared a holiday.",
        issued="2026-12-16",
    )
    assert told("kal college hai?", LIST, makes) == ["18 December 2026 (Friday) is a holiday"]
    undone = hit(
        "25 December 2026 is a working day instead of 28 December 2026.", issued="2026-12-01"
    )
    assert told("is 25th a holiday?", LIST, undone) is None


def test_a_holiday_moved_by_a_newer_list_is_not_confirmed():
    newer = hit(
        "3 RIVER DAY 07-04-2027 WEDNESDAY", title="List of Holidays 2027", issued="2026-12-01"
    )
    assert told("Is 8 April 2027 a holiday?", LIST, newer) is None
    assert told("Is 7 April 2027 a holiday?", LIST, newer) == [
        "Yes, 7 April 2027 (Wednesday) is a holiday: River Day"
    ]


def test_no_exams_on_a_listed_day():
    notice = hit("2. No examinations will be held on Sundays or on 13, 14 and 15 January 2027.")
    assert told("Are there exams on 14 January 2027?", notice, LIST) == [
        "No, no examinations will be held on 14 January 2027 (Thursday)",
        "14 January 2027 (Thursday) is a holiday: Kite Day",
    ]
    assert told("Are there exams on 12 January 2027?", notice, LIST) is None


def test_the_holidays_of_a_month():
    assert told("any holidays next month?", LIST) == ["Kite Day: 14 January 2027 (Thursday)"]


def test_the_holidays_declared_for_one_reason():
    first = hit("18 December 2026 is declared a holiday in view of the storm.", title="Storm Asha")
    second = hit("21 December 2026 is declared a holiday in view of the storm.", title="Storm Bina")
    other = hit("22 December 2026 is declared a holiday for the sports day.", title="Sports")
    assert told("list all holidays declared because of storms", LIST, first, second, other) == [
        "18 December 2026 (Friday): Storm Asha",
        "21 December 2026 (Monday): Storm Bina",
    ]
    assert told("list all holidays declared because of floods", LIST, first) is None


def test_a_sum_the_student_gives_is_not_added_again():
    assert asked_sums("I have 15% and 10%. Can I get 25% in total?") == []
    assert asked_sums("15 and 10 in total?") == ["15 + 10 = 25"]


# --- the rule itself ----------------------------------------------------------------------

RULES = src(
    1,
    "Reading Room\nThe reader should have a minimum of 70% attendance in the reading hours.\n"
    "No request is considered for readers below 50% attendance.\n"
    "A reader may sit in the reading room while a request is being processed.\n"
    "The cumulative loan given to any reader should not exceed a maximum of 15% of the shelf.",
    title="Library Rules",
)


@pytest.mark.parametrize(
    ("question", "part"),
    [
        ("My attendance is 55%. Can I send a request?", "No request is considered"),
        ("May I sit in the reading room while my request is being processed?", "A reader may sit"),
        ("I have 10% loan and 8% loan of one shelf. Is 18% in total fine?", "18% is more than 15%"),
        ("how many leaves can I take", "at most 30% of the classes"),
    ],
)
def test_the_rule_in_the_documents_own_words(question, part):
    text = rule_for(question, [RULES])
    assert part in text and "[S1]" in text


@pytest.mark.parametrize(
    "question",
    ["Is there a swimming pool?", "What is the fine for a lost book?", "How much is the room fee?"],
)
def test_nothing_close_is_no_rule(question):
    assert rule_for(question, [RULES]) == ""


NAME = src(2, "The money will be released in the name of Hall warden. Ask Hill College.")


def test_a_copied_sentence_with_another_name_becomes_the_source():
    wrong = "The grant is released in the name of Hill College [S1]."
    right = "It is released in the name of the Hall warden [S2]."
    fixed = "The money will be released in the name of Hall warden [S2]."
    assert right_ending(wrong, "In whose name is it released?", [RULES, NAME]) == fixed
    assert right_ending(right, "In whose name is it released?", [RULES, NAME]) in (right, fixed)
    assert right_ending(wrong, "How is it released?", [RULES, NAME]) == wrong


def test_a_no_that_hides_a_second_way_becomes_the_whole_rule():
    text = (
        "1.1) Every student may ask for the grant once. 1.2) A student must have a minimum CGPA "
        "of 8.00 to apply, or a minimum CGPA of 7.00 and one printed story."
    )
    one = [src(1, text)]
    said = "No, a minimum CGPA of 8.00 is needed [S1]."
    shown = second_way(said, "Can I apply with a CGPA of 7.5?", one)
    assert shown.startswith("A student must have") and "7.00 and one printed story [S1]" in shown
    assert second_way(said, "Can I apply with a CGPA of 6.5?", one) == said
    assert second_way(said, "Can I apply?", one) == said


# --- the student's own figure, another year -----------------------------------------------


def test_the_students_own_cgpa_needs_no_source_but_a_limit_does():
    grant = {1: src(1, "A student must have a minimum CGPA of 8.00 to apply.")}
    q = "Can I apply with a CGPA of 7.5?"
    assert ground_answer("A CGPA of 7.5 is below 8.00 [S1].", grant, question=q).kept == 1
    assert ground_answer("The minimum is 7.5 [S1].", grant, question=q).kept == 0
    assert ground_answer("A CGPA of 6.5 is enough [S1].", grant, question=q).kept == 0


def test_an_answer_for_another_year_is_refused():
    sources = {1: src(1, "The book fair is on 8 March 2026.", date="2026-01-05")}
    said = "It is on 8 March 2026 [S1]."
    assert other_year(said, "When is the book fair 2028?", sources)
    assert not other_year(said, "When is the book fair 2026?", sources)
    assert not other_year(said, "When is the book fair?", sources)
    plan = {1: src(1, "Plan for AY 2027-28: the fair is on 8 March 2026.")}
    assert not other_year(said, "When is the book fair 2028?", plan)


# --- the asker's own branch, and a date at the top of a circular --------------------------

WEEK = hit("S. No.: 1, Details: Workshop Tests, Date: 21.12.2026 to 24.12.2026, Day: Monday")
OWN = hit(
    "ADC/Office/Circular/24/2026\u201327 | Date: 10.12.2026\n"
    "S. No.: 1., Workshop: Welding, Date: 22.12.2026, Day: Tuesday",
    title="Workshop Tests - ECE",
)


def test_the_date_of_the_circular_is_no_other_date():
    plan = Plan("fields", [_fact_of("", rows_of([WEEK])[0])])
    assert other_dates(plan, rows_of([OWN])) == []
    moved = hit("Workshop Tests are held on 28.12.2026.", title="Change")
    assert len(other_dates(plan, rows_of([moved]))) == 1


@pytest.mark.parametrize("mine", [True, False])
def test_the_askers_own_circular_comes_first(mine):
    plan = Plan("fields", [_fact_of("", rows_of([WEEK])[0])])
    pieces = {h.document.id: [h] for h in (WEEK, OWN)}
    own_branch_first(plan, pieces, lambda d: mine and d.title.endswith("ECE"))
    assert plan.facts[0].text.startswith("Welding") is mine
    assert len(plan.facts) == (2 if mine else 1)


# --- small ones ---------------------------------------------------------------------------


def test_and_again_points_at_the_question_before():
    assert keeps_the_question("and again?", "When is the DBMS exam?", ["When is the DBMS exam?"])


async def test_the_default_fake_answer_cites_a_source_without_a_table():
    table, plain = "S. No.: 1, Lab: X", "Plain text."
    text = f"<sources>\n[S1] A page 1\n{table}\n\n[S2] B page 1\n{plain}\n</sources>"
    reply = await FakeLLM().complete([{"role": "user", "content": text}])
    assert reply.text == DEFAULT_FAKE_ANSWER.replace("S1", "S2")


async def test_a_day_is_answered_without_the_ai_and_never_from_a_draft(
    app, db_client, db_session, settings
):
    ws = await make_workspace(db_session, name="Hill College")
    await make_doc_with_chunks(
        db_session, ws, ["1 LAMP DAY 25-12-2090 MONDAY\nIs a holiday list."], title="Holidays 2090"
    )
    await make_doc_with_chunks(
        db_session, ws, ["1 SECRET DAY 24-12-2090 SUNDAY"], title="Holidays draft", status="draft"
    )
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    llm = use_llm(app)
    _, events = await ask(db_client, "Is 25-12-2090 a holiday?")
    assert "Yes, 25 December 2090 (Monday) is a holiday: Lamp Day" in last(events)["content"]
    assert llm.calls == []
    _, events = await ask(db_client, "Is 24-12-2090 a holiday?")
    assert "Secret" not in last(events)["content"]
