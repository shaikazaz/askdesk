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


# --- 9G G-E1: a real boost, not a filter -----------------------------------------------------

CSE_RULE = "The CSE project review for final year students is on 5 March 2027 in lab 4."
GENERAL = [
    f"General notice {n}: the project review schedule and the final year timetable "
    f"for all students are on the notice board, item {n}."
    for n in range(10)
]


@pytest.fixture
async def big_ws(db_session):
    """10+ documents: ten for everyone that share words with the question, and one CSE-only
    document that answers it (the old sort put all ten first and kept only 8)."""
    workspace = await make_workspace(db_session)
    workspace.settings = {"profile_options": {"programmes": ["CSE", "ECE", "ME"]}}
    for n, text in enumerate(GENERAL):
        await make_doc_with_chunks(db_session, workspace, [text], title=f"General notice {n}")
    cse = await make_doc_with_chunks(
        db_session, workspace, [CSE_RULE], title="Circular 40: CSE project review"
    )
    cse.applies_to = {"programmes": ["CSE"]}
    await db_session.flush()
    return workspace


async def test_a_relevant_rule_for_another_branch_still_reaches_the_answer(
    app, db_client, db_session, settings, big_ws
):
    await _member(db_client, db_session, settings, big_ws, {"programme": "ECE", "year": 4})
    llm = use_llm(app, "The CSE project review is on 5 March 2027 [S1].")
    # no branch named in the question: the asker's own (ECE) branch decides the boost
    await ask(db_client, "When is the project review for final year students?")
    block = _sources_block(llm)
    assert "Circular 40: CSE project review" in block  # in the context, not hidden
    assert "for CSE students only" in block  # and labelled


async def test_the_asker_branch_is_boosted_but_only_a_little(
    app, db_client, db_session, settings, big_ws
):
    # a CSE student: their circular comes first
    await _member(db_client, db_session, settings, big_ws, {"programme": "CSE", "year": 4})
    llm = use_llm(app, "The review is on 5 March 2027 [S1].")
    await ask(db_client, "When is the project review?")
    block = _sources_block(llm)
    assert block.index("Circular 40") < block.index("General notice")


def test_other_branch_hits_get_reserved_slots_when_the_asker_has_no_rule_of_their_own():
    # 9G G-E1, final form (after the Ollama check): with no top hit written for the asker's
    # branch, the best other-branch hits get the LAST two context slots (never hidden)
    from app.services.documents.profiles import ranked_by_fit

    fits = ["other", "everyone", "other"] + ["everyone"] * 9
    order = ranked_by_fit(list(range(len(fits))), lambda i: fits[i], top_n=8, reserve=2)
    assert order[:8][-2:] == [0, 2]  # the two other-branch hits in the last two slots
    assert order[:6] == [1, 3, 4, 5, 6, 7]  # everyone first, in the search's order


def test_the_askers_own_rule_keeps_the_old_order():
    # an ECE student with an ECE circular among the top hits: the ME version of the same rule
    # goes last as before (showing it next to the ECE one confused the small model, dev-113/114)
    from app.services.documents.profiles import ranked_by_fit

    fits = ["other", "everyone", "match"] + ["everyone"] * 9
    order = ranked_by_fit(list(range(len(fits))), lambda i: fits[i], top_n=8)
    assert order[0] == 2 and order[-1] == 0


async def test_shown_source_numbers_start_at_1_in_citation_order(
    app, db_client, db_session, settings, ws
):
    # 9G polish: an answer citing only [S2] said "Source 2" with no Source 1 on screen
    await _member(db_client, db_session, settings, ws, {"programme": "ECE", "year": 2})
    use_llm(app, "ME lab exams start on 12 January 2027 [S2].")
    # S1 is the ECE circular (the asker's), S2 the ME one; the answer cites only S2
    _, events = await ask(db_client, "When do the lab exams start?")
    done = last(events)
    assert done["answer_type"] == "answer", done["content"]
    assert [(c["n"], c["shown"]) for c in done["citations"]] == [(2, 1)]
    assert "Source 1 is for ME students, not ECE." in done["content"]
    assert "Source 2" not in done["content"]
