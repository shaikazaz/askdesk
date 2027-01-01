"""Verified-answer matching before normal search (SPEC F3).

- A near-identical question gets the approved answer ("Verified answer to: '...'"), with no
  search and no LLM call. "Not my question" (skip_verified) gives normal search.
- A per-workspace flag turns it off.
- Near-miss questions must NOT match: "DBMS exam" vs "DBMS lab exam" and the pairs from the
  pilot documents in tests/data/verified_match_pairs.json. The similarities there were
  measured with the real bge-m3 (scripts/tune_verified_match.py); the test checks the chosen
  threshold + number guard against them, offline.
"""

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import AuditLog
from app.services.authentication.permissions import Viewer
from app.services.rag.retrieval.verified import find_verified_answer, key_terms_agree, numbers_in
from tests.ask_helpers import ask, last, names, use_llm
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import EMBEDDER, add_verified, make_doc_with_chunks

PAIRS = json.loads(
    (Path(__file__).parent / "data" / "verified_match_pairs.json").read_text(encoding="utf-8")
)["pairs"]
THRESHOLD = Settings.model_fields["VERIFIED_MATCH_MIN_SIMILARITY"].default
Q = "When is the DBMS exam?"


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(
        db_session, workspace, ["The DBMS lab exam is on 3 November in lab 2."]
    )
    return workspace


@pytest.fixture
async def member(db_client, db_session, settings, ws):
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    return db_client


# --- through /ask -------------------------------------------------------------------------


async def test_a_near_identical_question_gets_the_verified_answer(app, member, db_session, ws):
    va = await add_verified(db_session, ws)
    llm = use_llm(app, "Search answer [S1].")
    _, events = await ask(member, "when is the DBMS exam")
    assert names(events) == ["meta", "token", "done"]
    done = last(events)
    assert done["answer_type"] == "verified"
    assert done["content"] == "Verified: 12 November, hall B."
    assert done["verified"]["id"] == str(va.id)
    assert done["verified"]["question"] == Q  # shown as "Verified answer to: '...'"
    assert [s["title"] for s in done["verified"]["sources"]] == ["Exam timetable"]
    assert llm.calls == []  # no LLM call, and the daily cap is not used


async def test_not_my_question_gives_normal_search(app, member, db_session, ws):
    await add_verified(db_session, ws)
    llm = use_llm(app, "The lab exam is on 3 November [S1].")
    _, events = await ask(member, Q, skip_verified=True)
    assert last(events)["answer_type"] == "answer"
    assert len(llm.calls) == 1


async def test_the_dbms_lab_exam_does_not_get_the_dbms_exam_answer(app, member, db_session, ws):
    await add_verified(db_session, ws)
    use_llm(app, "The lab exam is on 3 November [S1].")
    _, events = await ask(member, "When is the DBMS lab exam?")
    assert last(events)["answer_type"] == "answer"
    assert "verified" not in last(events)


async def test_the_flag_turns_matching_off_for_one_workspace(
    app, make_client, member, db_session, settings, ws
):
    await add_verified(db_session, ws)
    admin = await log_in(
        make_client(), db_session, settings, await make_active_user(db_session, ws, role="admin")
    )
    off = await admin.put(
        "/admin/feature-flags/verified_matching", json={"enabled": False}, headers=csrf(admin)
    )
    assert off.status_code == 200 and off.json()["enabled"] is False
    use_llm(app, "Search answer [S1].")
    _, events = await ask(member, Q)
    assert last(events)["answer_type"] == "answer"
    # another workspace keeps the default (on)
    other = await make_workspace(db_session)
    await add_verified(db_session, other)
    await log_in(member, db_session, settings, await make_active_user(db_session, other))
    _, events = await ask(member, Q)
    assert last(events)["answer_type"] == "verified"


async def test_flags_list_set_and_audit(make_client, db_session, settings, ws):
    admin = await log_in(
        make_client(), db_session, settings, await make_active_user(db_session, ws, role="admin")
    )
    [flag] = (await admin.get("/admin/feature-flags")).json()
    assert flag["key"] == "verified_matching" and flag["enabled"] is True and flag["default"]
    url = "/admin/feature-flags/verified_matching"
    await admin.put(url, json={"enabled": False}, headers=csrf(admin))
    await admin.put(url, json={"enabled": False}, headers=csrf(admin))  # no change, no row
    await admin.put(url, json={"enabled": True}, headers=csrf(admin))
    rows = await db_session.execute(
        select(AuditLog.details).where(AuditLog.action == "feature_flag")
    )
    assert [(d["from"], d["to"]) for d in rows.scalars()] == [(True, False), (False, True)]
    unknown = await admin.put(
        "/admin/feature-flags/nope", json={"enabled": True}, headers=csrf(admin)
    )
    assert unknown.status_code == 404


# --- the matcher --------------------------------------------------------------------------


def viewer(ws) -> Viewer:
    return Viewer(workspace_id=ws.id, role="member")


async def match(session, ws, asked, min_similarity=THRESHOLD):
    return await find_verified_answer(
        session, viewer(ws), EMBEDDER.vector(asked), min_similarity=min_similarity, asked=asked
    )


@pytest.mark.parametrize("pair", [p for p in PAIRS if p["kind"] == "near_miss"])
async def test_near_miss_pairs_never_match_through_the_matcher(db_session, ws, pair):
    await add_verified(db_session, ws, question=pair["verified"])
    assert await match(db_session, ws, pair["asked"]) is None


NUMBER_NEAR_MISSES = [
    p
    for p in PAIRS
    if p["kind"] == "near_miss" and numbers_in(p["asked"]) != numbers_in(p["verified"])
]


@pytest.mark.parametrize("pair", NUMBER_NEAR_MISSES)
async def test_the_number_guard_blocks_near_misses_even_with_a_low_threshold(db_session, ws, pair):
    """With the threshold at 0 only the number guard is left: it alone must stop every
    near-miss that differs by a number (2026/2027, 3/4 November, AY 2025-26/2026-27...)."""
    await add_verified(db_session, ws, question=pair["verified"])
    assert await match(db_session, ws, pair["asked"], min_similarity=0.0) is None


def test_seven_near_misses_differ_by_a_number():
    assert len(NUMBER_NEAR_MISSES) == 7  # + 2 Roman-numeral pairs (9C2 TR1)


async def test_a_near_miss_nearest_answer_does_not_hide_the_right_one(db_session, ws):
    await add_verified(db_session, ws, question="What are the holidays in 2027?")
    right = await add_verified(db_session, ws, question="Holidays in 2026 list please")
    found = await match(db_session, ws, "What are the holidays in 2026?", min_similarity=0.5)
    assert found is not None and found.id == right.id


def test_numbers_are_read_from_digits_and_words():
    assert numbers_in("When is the 6th convocation?") == {"6"}
    assert numbers_in("When is the sixth convocation?") == {"6"}
    assert numbers_in("AY 2025-26 odd semester") == {"2025", "26"}
    assert numbers_in("closed on 03 November") == {"3"}
    assert numbers_in("When is the DBMS exam?") == set()
    assert key_terms_agree("Holidays 2026", "holidays in 2026?")
    assert not key_terms_agree("Holidays 2026", "Holidays 2027")
    assert not key_terms_agree("What are the holidays?", "Holidays in 2027")


# --- the tuned threshold on the real bge-m3 similarities ----------------------------------


def test_the_tuning_set_has_the_required_pairs():
    near = [p for p in PAIRS if p["kind"] == "near_miss"]
    assert any(
        p["verified"] == "When is the DBMS exam?" and p["asked"] == "When is the DBMS lab exam?"
        for p in near
    )
    assert len(near) >= 6  # the DBMS pair + at least 5 from the pilot documents
    assert all("bge_m3" in p for p in PAIRS), "run scripts/tune_verified_match.py --write"


@pytest.mark.parametrize("pair", PAIRS, ids=lambda p: f"{p['kind']}: {p['asked']}")
def test_threshold_and_guard_decide_every_tuning_pair_right(pair):
    decision = pair["bge_m3"] >= THRESHOLD and key_terms_agree(pair["asked"], pair["verified"])
    if pair["kind"] == "near_miss":
        assert decision is False
    elif pair["kind"] == "same":
        assert decision is True  # near-identical rewordings must match
    # "reworded" (a different sentence for the same need) may go either way: when it
    # doesn't match, normal search answers it.


# --- 9C C1: relative dates ----------------------------------------------------------------


async def test_a_relative_date_question_never_gets_a_verified_answer(app, member, db_session, ws):
    # "Is tomorrow a holiday?" verified on Monday must not be served on Tuesday.
    await add_verified(db_session, ws, question="Is tomorrow a holiday?")
    use_llm(app, "The lab exam is on 3 November [S1].")
    _, events = await ask(member, "Is tomorrow a holiday?")
    assert last(events)["answer_type"] != "verified"


@pytest.mark.parametrize(
    "question",
    ["Is tomorrow a holiday?", "Any exam next week?", "holidays this year", "kab hai aaj exam"],
)
def test_relative_dates_are_recognised(question):
    from app.services.rag.retrieval.verified import has_relative_date

    assert has_relative_date(question)


@pytest.mark.parametrize("question", ["Is 3 November 2026 a holiday?", "Holidays in 2027"])
def test_fixed_dates_are_not_relative(question):
    from app.services.rag.retrieval.verified import has_relative_date

    assert not has_relative_date(question)


async def test_a_verified_answer_says_when_it_was_verified(app, member, db_session, ws):
    # 9C C2: "Verified on 17 Dec 2026" under the answer
    import datetime as dt

    va = await add_verified(db_session, ws)
    va.approved_at = dt.datetime(2026, 12, 16, 20, 0, tzinfo=dt.UTC)  # 17 Dec in Kolkata
    await db_session.flush()
    use_llm(app, "x")
    _, events = await ask(member, Q)
    assert last(events)["verified"]["verified_on"] == "2026-12-17"


async def test_not_my_question_leaves_the_rejected_answer_out_of_the_history(
    app, member, db_session, ws
):
    # 9C C8: the re-ask happens in the same conversation; the rejected verified answer must
    # not reach the LLM as history.
    await add_verified(db_session, ws)
    _, first = await ask(member, Q)
    assert last(first)["answer_type"] == "verified"
    llm = use_llm(app, "The lab exam is on 3 November [S1].")
    _, events = await ask(
        member, Q, skip_verified=True, conversation_id=last(first)["conversation_id"]
    )
    assert last(events)["answer_type"] == "answer"
    assert len(llm.calls) == 1  # no follow-up rewrite: the history is empty again
    assert "Verified: 12 November, hall B." not in "\n".join(m["content"] for m in llm.calls[0])


def test_roman_numerals_next_to_semester_or_year_are_numbers():
    # 9C2 TR1
    assert numbers_in("Semester IV fee") == {"4"}
    assert numbers_in("II year timetable") == {"2"}
    assert not key_terms_agree("Semester IV fee", "Semester VI fee")
    assert not key_terms_agree("II year timetable", "III year timetable")
    assert key_terms_agree("sem iv fee", "Semester 4 fee")
    assert numbers_in("Can I apply?") == set()  # the pronoun "I" is not a number


async def test_a_verified_question_typed_mid_conversation_is_matched_on_the_students_words(
    app, member, db_session, ws
):
    # 9F journeys: in a conversation the question is first rewritten into a standalone one
    # (D3). A rewrite may paraphrase a question that is itself a verified one; the student's
    # own words are tried first, then the rewritten question.
    await add_verified(db_session, ws)
    use_llm(app, "The library opens at 8 am [S1].")
    _, first = await ask(member, "When does the library open?")
    use_llm(app, "On which date is the DBMS end semester examination held for students?")
    _, events = await ask(member, Q, conversation_id=last(first)["conversation_id"])
    assert last(events)["answer_type"] == "verified"
    assert last(events)["content"] == "Verified: 12 November, hall B."


async def test_a_follow_up_still_matches_on_the_rewritten_question(app, member, db_session, ws):
    await add_verified(db_session, ws)
    use_llm(app, "The DBMS exam is in hall B [S1].")
    _, first = await ask(member, "Where is the DBMS exam held?")
    use_llm(app, Q)  # "and when?" -> the verified question
    _, events = await ask(member, "and when?", conversation_id=last(first)["conversation_id"])
    assert last(events)["answer_type"] == "verified"
