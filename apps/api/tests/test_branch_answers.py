"""9E E1: branch-aware answers. Documents for the asker's branch come first, nothing is hidden,
the answer says who a rule is for, and a branch question without a known branch gets a
clarify question (no LLM call)."""

import pytest

from tests.ask_helpers import ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

ECE = "Lab exams for ECE students start on 10 January 2027 in the electronics block."
ME = "Lab exams for ME students start on 12 January 2027 in the workshop."
ANSWER_ECE = "Lab exams start on 10 January 2027 [S1]."
ANSWER_ME = "Lab exams start on 12 January 2027 [S1]."


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    workspace.settings = {"profile_options": {"programmes": ["CSE", "ECE", "ME"]}}
    ece = await make_doc_with_chunks(
        db_session, workspace, [ECE], title="Circular 31: ECE lab exams"
    )
    me = await make_doc_with_chunks(db_session, workspace, [ME], title="Circular 32: ME lab exams")
    ece.applies_to = {"programmes": ["ECE"]}
    me.applies_to = {"programmes": ["ME"]}
    await db_session.flush()
    return workspace


async def _member(db_client, db_session, settings, ws, profile=None):
    user = await make_active_user(db_session, ws)
    user.profile = profile or {}
    await db_session.flush()
    await log_in(db_client, db_session, settings, user)
    return user


def _sources_block(llm) -> str:
    return llm.calls[-1][-1]["content"]


async def test_without_a_branch_the_answer_asks_which_one(app, db_client, db_session, settings, ws):
    await _member(db_client, db_session, settings, ws)
    llm = use_llm(app, ANSWER_ECE)
    _, events = await ask(db_client, "When do the lab exams start?")
    done = last(events)
    assert done["answer_type"] == "clarify"
    assert done["content"].startswith("Which branch are you in?")
    assert "ECE" in done["content"] and "ME" in done["content"]
    assert {s["title"] for s in done["suggestions"]} == {
        "Circular 31: ECE lab exams",
        "Circular 32: ME lab exams",
    }
    assert llm.calls == []


async def test_an_ece_student_gets_the_ece_rule_first_and_is_told_who_it_is_for(
    app, db_client, db_session, settings, ws
):
    await _member(db_client, db_session, settings, ws, {"programme": "ECE", "year": 2})
    llm = use_llm(app, ANSWER_ECE)
    _, events = await ask(db_client, "When do the lab exams start?")
    done = last(events)
    assert done["answer_type"] == "answer"
    block = _sources_block(llm)
    # both documents are there (never hidden), the ECE one first
    assert block.index("Circular 31") < block.index("Circular 32")
    assert "for ECE students only" in block and "for ME students only" in block
    assert "The student asking is in ECE 2nd year." in block  # the profile note
    assert done["content"].endswith("Source 1 is for ECE students.")
    assert done["citations"][0]["applies_to"] == "For ECE"


async def test_a_branch_named_in_the_question_wins(app, db_client, db_session, settings, ws):
    await _member(db_client, db_session, settings, ws, {"programme": "ECE"})
    llm = use_llm(app, ANSWER_ME)
    _, events = await ask(db_client, "When do the ME lab exams start?")
    block = _sources_block(llm)
    assert block.index("Circular 32") < block.index("Circular 31")
    assert last(events)["content"].endswith("Source 1 is for ME students.")


async def test_a_rule_for_another_branch_says_so(app, db_client, db_session, settings, ws):
    # the asker is CSE: neither circular is theirs; both are shown, the answer names who
    await _member(db_client, db_session, settings, ws, {"programme": "CSE"})
    use_llm(app, ANSWER_ECE)
    _, events = await ask(db_client, "When do the lab exams start?")
    assert last(events)["content"].endswith("is for ECE students, not CSE.")


async def test_documents_for_everyone_have_no_note(app, db_client, db_session, settings):
    plain = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, plain, [ECE], title="Lab exams")
    await _member(db_client, db_session, settings, plain)
    use_llm(app, ANSWER_ECE)
    _, events = await ask(db_client, "When do the lab exams start?")
    done = last(events)
    assert done["answer_type"] == "answer"
    assert "is for" not in done["content"]
    assert done["citations"][0]["applies_to"] is None
