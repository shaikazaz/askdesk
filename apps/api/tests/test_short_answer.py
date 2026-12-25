"""D93: a small local model is asked with few sources and a short prompt first, and the answer
check no longer deletes right answers. All documents are invented."""

import pytest

from app.providers.fakes import FakeLLM
from app.services import answer
from app.services import short_answer as sa
from app.services.grounding import (
    cite_quotes,
    ground_answer,
    question_counts,
    split_sentences,
    without_false_missing,
)
from app.services.personal_records import classify
from app.services.verdict import unsound
from tests.ask_helpers import all_prompt_text, ask, last, shown_text, use_llm, use_llms
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks
from tests.test_grounding import src

LIBRARY = src(
    1,
    "A reader should have a minimum of 70% attendance in the reading hours. If the request is "
    "rejected, the library card will be cancelled at once. The form is signed in the name of "
    "Reading Room supervisor.",
    title="Library Rules",
)
TRAVEL = src(2, "The travel desk opens at nine. Tickets are paid by the student.", title="Travel")
SOURCES = {1: LIBRARY, 2: TRAVEL}


# --- the answer check ---------------------------------------------------------------------


def test_a_bare_value_is_an_answer_but_a_bare_yes_is_not():
    assert ground_answer("70% [S1]", SOURCES).kept == 1
    for text in ("Yes [S1]", "No. [S1]", "Source: [S1]", "[S1][S2]", "S.1 [S1]"):
        assert ground_answer(text, SOURCES).kept == 0, text


def test_a_bare_value_still_has_to_stand_in_its_source():
    assert ground_answer("75% [S1]", SOURCES).kept == 0


def test_a_copied_sentence_gets_its_source():
    text = "If the request is rejected, the library card will be cancelled at once."
    assert cite_quotes(text, SOURCES) == text[:-1] + " [S1]."


@pytest.mark.parametrize(
    "text",
    [
        "You lose access to the building for a year.",  # not in any source
        "The library card is free.",  # shares only a few words
        "Not in the documents: the library card will be cancelled at once.",
    ],
)
def test_a_sentence_in_other_words_gets_no_source(text):
    assert cite_quotes(text, SOURCES) == text


def test_articles_do_not_hide_where_a_sentence_comes_from():
    out = ground_answer("In the name of the Reading Room supervisor [S2].", SOURCES)
    assert "[S1]" in out.text and "[S2]" not in out.text


def test_a_wrong_missing_label_goes_and_a_right_one_stays():
    q = "What happens when it is rejected?"
    said = "If the request is rejected, the library card will be cancelled at once [S1]."
    assert without_false_missing("Not in the documents: " + said, q, SOURCES) == said
    for text in (
        "Not in the documents: the price of a lost library card",
        "Not in the documents: What happens when it is rejected? [S1]",
        "Not in the documents: The card will be blocked for two years by the warden [S1].",
    ):
        assert without_false_missing(text, q, SOURCES) == text


def test_rs_does_not_end_a_sentence():
    assert len(split_sentences("The fee is Rs. 450 a year [S1].")) == 1


# --- the question about a rule is not about a record ---------------------------------------


def test_a_rule_question_with_my_attendance_goes_to_the_documents():
    assert classify("Is a note from the dentist enough to get my attendance condoned?") is None
    assert classify("What is my attendance?") == "personal"


# --- the short way ------------------------------------------------------------------------


def test_the_students_number_is_compared_by_code():
    notes = sa.number_notes("My attendance is 66%, may I read?", [LIBRARY])
    assert notes == ["66% is less than 70%"]


def test_a_percentage_that_is_no_limit_is_not_compared():
    other = src(1, "In 2025 the library bought 30% new books.")
    assert sa.number_notes("My attendance is 66%, may I read?", [other]) == []


def test_missed_classes_are_worked_out_by_code():
    notes = sa.number_notes("50 classes hui, kitni miss kar sakta?", [LIBRARY])
    assert any("50 - 35 = 15 can be missed" in n for n in notes)
    q = "50 classes hui, kitni miss kar sakta?"
    counts = question_counts(q)
    good = ground_answer("You can miss 15 classes [S1].", SOURCES, question=q, counts=counts)
    bad = ground_answer("You can miss 35 classes [S1].", SOURCES, question=q, counts=counts)
    assert (good.kept, bad.kept) == (1, 0)


@pytest.mark.parametrize(
    ("question", "yes_no"),
    [
        ("Can I read with 66%?", True),
        ("66% hai, padh sakta?", True),
        ("How much do I pay?", False),
        ("kitni miss kar sakta?", False),
    ],
)
def test_yes_no_questions(question, yes_no):
    assert sa.is_yes_no(question) is yes_no
    start = sa.short_messages(question, "[S1] x", [])[0]["content"]
    assert ("Start with Yes or No" in start) is yes_no


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("NOT_FOUND", ""),
        ("NOT_FOUND [S2]", ""),
        ("Nobody knows this.", ""),
        ("No, the rules do not mention travel [S1].", ""),
        ("The desk does not specifically mention it [S2].", ""),
        ("It is not provided on Sundays [S2].", "It is not provided on Sundays [S2]."),
        ("No [S1] The card is needed.", "No, the card is needed [S1]."),
        ("According to [S2], the desk opens at nine.", "The desk opens at nine [S2]."),
        ("Yes [S1]: it is open [S2].", "Yes [S1]: it is open [S2]."),
    ],
)
def test_the_reply_is_tidied(reply, expected):
    assert sa.cleaned(reply, "Is it open?", SOURCES) == expected


# --- through the API ----------------------------------------------------------------------

BOOK = "A reader may keep a library book for 21 days. After that the desk asks for it back."
QUESTION = "How long may a reader keep a library book?"
GOOD = "A reader may keep a library book for 21 days [S1]."


@pytest.fixture
async def member(app, db_client, db_session, settings):
    app.state.settings = app.state.settings.model_copy(update={"SHORT_ANSWER_FIRST": True})
    ws = await make_workspace(db_session, name="Reading Department")
    await make_doc_with_chunks(db_session, ws, [BOOK], title="Library Rules")
    await make_doc_with_chunks(
        db_session, ws, ["A library book may be kept for 99 days."], title="Plan", status="draft"
    )
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    return user


async def test_the_short_way_answers_with_one_call(app, db_client, member):
    llm = use_llm(app, GOOD)
    _, events = await ask(db_client, QUESTION)
    done = last(events)
    assert (len(llm.calls), done["prompt_version"]) == (1, "short-v1")
    assert (done["answer_type"], done["content"]) == ("answer", GOOD)
    assert done["citations"][0]["title"] == "Library Rules"


async def test_the_short_way_never_shows_a_draft_to_a_member(app, db_client, member):
    llm = use_llm(app, GOOD)
    await ask(db_client, QUESTION)
    assert "21 days" in all_prompt_text(llm) and "99 days" not in all_prompt_text(llm)


@pytest.mark.parametrize("first", ["NOT_FOUND", "For 45 days [S1].", "Ask the warden."])
async def test_a_short_reply_that_fails_goes_the_usual_way(
    app, db_client, member, monkeypatch, first
):
    monkeypatch.setattr(answer, "by_rule", lambda *_: ("", {}))  # no rule is close enough
    llm = use_llm(app, first, GOOD)
    _, events = await ask(db_client, QUESTION)
    done = last(events)
    assert (len(llm.calls), done["prompt_version"]) == (2, "answer-v8")
    assert shown_text(events) == GOOD


async def test_when_the_ai_finds_nothing_the_rule_itself_is_shown(app, db_client, member):
    llm = use_llm(app, "NOT_FOUND")
    _, events = await ask(db_client, QUESTION)
    done = last(events)
    assert len(llm.calls) == 1 and done["content"].startswith("A reader may keep a library book")
    assert "99 days" not in done["content"]  # the draft
    assert done["citations"][0]["title"] == "Library Rules"


async def test_larger_models_do_not_take_the_short_way(app, db_client, member):
    llm = FakeLLM([GOOD], provider="groq")
    use_llms(app, llm, FakeLLM([GOOD], provider="ollama"))
    _, events = await ask(db_client, QUESTION)
    assert (len(llm.calls), last(events)["prompt_version"]) == (1, "answer-v8")


async def test_a_list_question_does_not_take_the_short_way(app, db_client, member):
    use_llm(app, GOOD)
    _, events = await ask(db_client, "List all rules about a library book")
    assert last(events)["prompt_version"] != "short-v1"


# --- a verdict must follow from its own reason --------------------------------------------


@pytest.mark.parametrize(
    ("question", "text", "wrong"),
    [
        ("Can I read with 80%?", "No, a minimum of 70% is needed [S1].", True),
        ("Can I read with 60%?", "Yes, a minimum of 70% is needed [S1].", True),
        ("Can I read with 60%?", "No, a minimum of 70% is needed [S1].", False),
        ("Can I read with 80%?", "Yes, a minimum of 70% is needed [S1].", False),
        ("Can I read with 70%?", "Yes, at least 70% is needed [S1].", False),
        ("Can I take 20% home?", "No, the maximum is 15% [S1].", False),
        ("Can I take 10% home?", "No, the maximum is 15% [S1].", True),
        ("I have 65%. May I ask again?", "No, nobody below 60% may ask [S1].", True),
        ("May I read while my request is open?", "No, if it is rejected, the card goes.", True),
        ("May I read if my request is rejected?", "No, if it is rejected, the card goes.", False),
        ("May I read while my request is open?", "Yes, if it is still open [S1].", False),
        ("How long is it open?", "It is open if the warden is there [S1].", False),
    ],
)
def test_a_verdict_against_its_own_reason_is_refused(question, text, wrong):
    assert unsound(text, question) is wrong


def test_the_marker_goes_to_the_source_that_prints_the_limit():
    sources = {1: TRAVEL, 2: LIBRARY}
    q = "My attendance is 66%, may I read?"
    out = sa.cleaned("No [S1] 66% is less than 70%, the minimum.", q, sources)
    assert out == "No, 66% is less than 70%, the minimum [S2]."
    # a number that no source prints as a limit keeps its marker and is refused later
    kept = sa.cleaned("No [S1] 66% is less than 90%, the minimum.", q, sources)
    assert "[S1]" in kept
    assert ground_answer(kept, sources, question=q, counts=question_counts(q)).kept == 0


async def test_a_wrong_no_is_not_shown(app, db_client, db_session, member):
    use_llm(app, "No, nobody may keep it if the desk is closed [S1].", "NOT_FOUND", "NOT_FOUND")
    _, events = await ask(db_client, "May a reader keep a library book for 20 days?")
    done = last(events)
    assert "nobody" not in done["content"] and "21 days" in done["content"]  # the rule instead


def test_a_wrong_no_becomes_the_rule_and_the_comparison():
    reply = "No [S1] A reader should have a minimum of 70% attendance in the reading hours."
    assert sa.cleaned(reply, "Can I read with 80% attendance?", SOURCES) == (
        "A reader should have a minimum of 70% attendance in the reading hours [S1]. "
        "80% is more than 70% [S1]."
    )
    # a reason that denies it cannot be turned around
    denied = "No [S1] You cannot read, a minimum of 70% attendance is needed."
    assert sa.cleaned(denied, "Can I read with 80% attendance?", SOURCES) == ""


def test_every_sentence_after_the_verdict_is_checked_by_itself():
    out = sa.cleaned("No [S1] The card is needed. Ask at the desk.", "Is it open?", SOURCES)
    assert out == "No, the card is needed [S1]. Ask at the desk [S1]."
