"""Staff insights (SPEC G2) and the weekly blind review CSV (SPEC G3), with known numbers."""

import csv
import datetime as dt
import io
import re

import pytest
from sqlalchemy import select

from app.models import Escalation, Feedback, Message
from app.services.insights import content_words, group_gaps
from tests.auth_helpers import log_in, make_active_user, make_guest
from tests.factories import make_answer, make_workspace

NOW = dt.datetime.now(dt.UTC)
H = dt.timedelta(hours=1)


def feedback(answer: Message, user, rating: str, reason=None, comment=None, when=NOW):
    return Feedback(
        workspace_id=answer.workspace_id,
        message_id=answer.id,
        user_id=user.id,
        rating=rating,
        reason=reason,
        comment=comment,
        created_at=when,
        updated_at=when,
    )


@pytest.fixture
async def world(db_session, settings):
    ws = await make_workspace(db_session)
    other = await make_workspace(db_session)
    demo = await make_workspace(db_session, slug=settings.DEMO_WORKSPACE_SLUG, is_demo=True)
    a, b = await make_active_user(db_session, ws), await make_active_user(db_session, ws)
    s = db_session
    a1 = await make_answer(
        s, ws, a, question="When is the DBMS exam?", latency_ms=1000, created_at=NOW - 5 * H
    )
    a2 = await make_answer(
        s,
        ws,
        a,
        question="When is the DBMS exam date?",
        answer_type="not_found",
        latency_ms=200,
        created_at=NOW - 4 * H,
    )
    a3 = await make_answer(
        s,
        ws,
        b,
        question="Hostel wifi password?",
        answer_type="not_found",
        latency_ms=300,
        created_at=NOW - 3 * H,
    )
    a4 = await make_answer(
        s,
        ws,
        b,
        question="When is the convocation?",
        latency_ms=2000,
        created_at=NOW - 2 * H,
        citations=[{"marker": "S1", "title": "Notification 51", "page": 1}],
    )
    old = await make_answer(
        s,
        ws,
        a,
        question="Old question?",
        answer_type="not_found",
        created_at=NOW - dt.timedelta(days=10),
    )
    other_user = await make_active_user(s, other)
    elsewhere = await make_answer(
        s, other, other_user, question="Other workspace?", answer_type="not_found"
    )
    s.add_all(
        [
            feedback(a1, a, "up"),
            feedback(a2, a, "down", "incomplete"),
            feedback(a4, b, "down", "wrong", "the date is old"),
            feedback(old, a, "up", when=NOW - dt.timedelta(days=10)),
            feedback(elsewhere, (await make_active_user(s, other)), "down", "wrong"),
            Escalation(
                workspace_id=ws.id,
                user_id=a.id,
                message_id=a2.id,
                question="DBMS?",
                status="answered",
                created_at=NOW - 3 * H,
                answered_at=NOW - 1 * H,
            ),
            Escalation(workspace_id=ws.id, user_id=b.id, question="Fees?", created_at=NOW),
            Escalation(
                workspace_id=ws.id,
                user_id=b.id,
                question="Old?",
                created_at=NOW - dt.timedelta(days=9),
                answered_at=NOW - dt.timedelta(days=9) + H,
                status="answered",
            ),
            Escalation(workspace_id=other.id, user_id=other_user.id, question="x", created_at=NOW),
        ]
    )
    await s.flush()
    return {
        "ws": ws,
        "other": other,
        "answers": [a1, a2, a3, a4],
        "member": a,
        "staff": await make_active_user(s, ws, role="staff"),
        "admin": await make_active_user(s, ws, role="admin"),
        "other_staff": await make_active_user(s, other, role="staff"),
        "guest": await make_guest(s, demo),
    }


async def get_as(db_client, db_session, settings, user, url, **kw):
    await log_in(db_client, db_session, settings, user)
    return await db_client.get(url, **kw)


async def test_insights_numbers(db_client, db_session, settings, world):
    response = await get_as(db_client, db_session, settings, world["staff"], "/insights")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["days"] == 7
    assert (data["questions"], data["answers"], data["not_found"]) == (4, 4, 2)
    assert (data["thumbs_up"], data["thumbs_down"], data["helpful_rate"]) == (1, 2, 33.3)
    # 9C2 TR7: the rate counts escalations of answers (1 of 4 answers), not direct ones
    assert (data["escalations"], data["escalation_rate"]) == (2, 25.0)
    assert data["median_response_seconds"] == 7200 and data["escalations_answered"] == 1
    assert data["median_answer_ms"] == 650  # median of 200, 300, 1000, 2000


async def test_knowledge_gaps_and_thumbs_down_list(db_client, db_session, settings, world):
    data = (await get_as(db_client, db_session, settings, world["staff"], "/insights")).json()
    gaps = data["knowledge_gaps"]
    assert sorted(
        (g["question"], g["count"], g["not_found"], g["thumbs_down"]) for g in gaps
    ) == sorted(
        [
            ("When is the DBMS exam date?", 1, 1, 1),  # 9C2 TR6: one answer = one gap
            ("Hostel wifi password?", 1, 1, 0),
            ("When is the convocation?", 1, 0, 1),
        ]
    )
    down = {d["question"]: d for d in data["thumbs_down_list"]}
    assert set(down) == {"When is the convocation?", "When is the DBMS exam date?"}
    convocation = down["When is the convocation?"]
    assert convocation["reason"] == "wrong" and convocation["comment"] == "the date is old"
    assert convocation["sources"] == [{"title": "Notification 51", "page": 1}]
    assert convocation["escalated"] is False
    assert down["When is the DBMS exam date?"]["escalated"] is True
    text = response_text = str(data)
    assert "Other workspace?" not in response_text and "Old question?" not in text


async def test_a_longer_period_counts_older_rows(db_client, db_session, settings, world):
    data = (
        await get_as(
            db_client, db_session, settings, world["staff"], "/insights", params={"days": 30}
        )
    ).json()
    assert data["questions"] == 5 and data["thumbs_up"] == 2 and data["escalations"] == 3
    assert data["median_response_seconds"] == 5400  # 2 h and 1 h
    assert "Other workspace?" not in str(data)


async def test_insights_only_use_the_viewers_workspace(db_client, db_session, settings, world):
    data = (await get_as(db_client, db_session, settings, world["other_staff"], "/insights")).json()
    assert (data["questions"], data["thumbs_down"], data["escalations"]) == (1, 1, 1)
    assert [g["question"] for g in data["knowledge_gaps"]] == ["Other workspace?"]


@pytest.mark.parametrize(("who", "status"), [("member", 403), ("guest", 403), ("admin", 200)])
async def test_who_may_see_insights(db_client, db_session, settings, world, who, status):
    response = await get_as(db_client, db_session, settings, world[who], "/insights")
    assert response.status_code == status


async def test_bad_period_is_422(db_client, db_session, settings, world):
    for days in (0, 91):
        response = await get_as(
            db_client, db_session, settings, world["staff"], "/insights", params={"days": days}
        )
        assert response.status_code == 422


def test_similar_wording_is_one_gap():
    groups = group_gaps(
        [
            ("hostel wifi password?", "not_found"),
            ("What is the wifi password of the hostel", "not_found"),
            ("Wi-Fi password in hostels", "thumbs_down"),
            ("canteen menu today", "not_found"),
        ]
    )
    assert [(g.question, g.count) for g in groups] == [
        ("hostel wifi password?", 2),
        ("Wi-Fi password in hostels", 1),  # "wi fi" is not "wifi": kept apart, never merged wrongly
        ("canteen menu today", 1),
    ]
    assert content_words("When are the holidays?") == frozenset({"holiday"})


# --- weekly review CSV (SPEC G3) -----------------------------------------------------------


@pytest.fixture
async def review_world(db_session, world):
    ws = world["ws"]
    ws.settings = {"roll_number_pattern": r"AP\d{11}"}
    s = db_session
    for i in range(22):
        await make_answer(
            s,
            ws,
            world["member"],
            question=(
                f"Question {i}: call me on 9876543210 or ravi@student.example.edu, AP22110010001"
            )
            if i == 0
            else f"Question {i}?",
            content='=HYPERLINK("http://evil.example","x") [S1]' if i == 1 else f"Answer {i} [S1].",
            provider="groq",
            model="openai/gpt-oss-20b",
            prompt_version="answer-v4",
            citations=[{"marker": "S1", "title": "Exam Rules", "page": 2}],
            created_at=NOW - dt.timedelta(minutes=i),
        )
    await make_answer(s, ws, world["member"], question="error", answer_type="error")
    await s.flush()
    return world


async def make_review(db_client, db_session, settings, user):
    await log_in(db_client, db_session, settings, user)
    from tests.auth_helpers import csrf

    return await db_client.post("/reviews", headers=csrf(db_client))


def read_csv(response) -> list[dict]:
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    return list(csv.DictReader(io.StringIO(response.text.lstrip("﻿"))))


async def test_a_review_has_20_random_answers_of_the_week(
    db_client, db_session, settings, review_world
):
    response = await make_review(db_client, db_session, settings, review_world["staff"])
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["count"] == 20 and body["days"] == 7
    listed = await db_client.get("/reviews")
    assert [r["id"] for r in listed.json()] == [body["id"]]


async def test_the_review_csv_is_blind_masked_and_safe(
    db_client, db_session, settings, review_world
):
    review = (await make_review(db_client, db_session, settings, review_world["staff"])).json()
    response = await db_client.get(f"/reviews/{review['id']}/answers.csv")
    assert response.status_code == 200
    rows = read_csv(response)
    assert list(rows[0]) == ["id", "question", "answer", "sources", "grade", "note"]
    assert [r["id"] for r in rows] == [f"R{i:02d}" for i in range(1, 21)]
    text = response.text
    for hidden in ("gpt-oss", "answer-v4", "groq", "openai"):
        assert hidden not in text  # blind review: no model, provider or prompt version
    assert all(
        r["sources"] == "Exam Rules p2" for r in rows if r["question"].startswith("Question")
    )
    assert all(r["grade"] == "" and r["note"] == "" for r in rows)
    # personal data masked like the logs; formulas escaped (CSV injection)
    assert "9876543210" not in text and "ravi@" not in text and "AP22110010001" not in text
    masked = [r for r in rows if r["question"].startswith("Question 0")]
    if masked:
        assert "98******10" in masked[0]["question"]
        assert "r***@student.example.edu" in masked[0]["question"]
    for r in rows:
        assert not re.match(r"^[=+\-@]", r["answer"])


async def test_the_masking_and_escaping_always_apply(db_client, db_session, settings, review_world):
    """All 22 answers fit when the batch is smaller: make sure rows 0 and 1 are checked."""
    from app.api import insights as api

    api.REVIEW_SIZE, old = 30, api.REVIEW_SIZE
    try:
        review = (await make_review(db_client, db_session, settings, review_world["staff"])).json()
    finally:
        api.REVIEW_SIZE = old
    assert review["count"] == 26  # 22 + the world's 4; the error answer is not reviewed
    rows = read_csv(await db_client.get(f"/reviews/{review['id']}/answers.csv"))
    q0 = next(r for r in rows if r["question"].startswith("Question 0"))
    assert "98******10" in q0["question"] and "r***@student.example.edu" in q0["question"]
    assert "AP22110010001" not in q0["question"]
    formula = next(r for r in rows if "HYPERLINK" in r["answer"])
    assert formula["answer"].startswith("'=")


async def test_only_admins_get_the_key(db_client, db_session, settings, review_world):
    review = (await make_review(db_client, db_session, settings, review_world["staff"])).json()
    assert (await db_client.get(f"/reviews/{review['id']}/key.csv")).status_code == 403
    await log_in(db_client, db_session, settings, review_world["admin"])
    response = await db_client.get(f"/reviews/{review['id']}/key.csv")
    assert response.status_code == 200
    rows = read_csv(response)
    # the sample is random: the world's 4 answers have no model, the other 22 do
    assert len(rows) == 20
    with_model = [r for r in rows if r["model"]]
    assert with_model and {r["model"] for r in with_model} == {"openai/gpt-oss-20b"}
    assert {(r["prompt_version"], r["provider"]) for r in with_model} == {("answer-v4", "groq")}


async def test_another_workspaces_review_is_404(db_client, db_session, settings, review_world):
    review = (await make_review(db_client, db_session, settings, review_world["staff"])).json()
    await log_in(db_client, db_session, settings, review_world["other_staff"])
    assert (await db_client.get(f"/reviews/{review['id']}/answers.csv")).status_code == 404
    assert (await db_client.get("/reviews")).json() == []


async def test_members_cannot_make_or_read_reviews(db_client, db_session, settings, review_world):
    review = (await make_review(db_client, db_session, settings, review_world["staff"])).json()
    response = await make_review(db_client, db_session, settings, review_world["member"])
    assert response.status_code == 403
    assert (await db_client.get(f"/reviews/{review['id']}/answers.csv")).status_code == 403


async def test_no_answers_this_week_is_409(db_client, db_session, settings):
    ws = await make_workspace(db_session)
    staff = await make_active_user(db_session, ws, role="staff")
    response = await make_review(db_client, db_session, settings, staff)
    assert response.status_code == 409


async def test_the_insights_screen_masks_personal_data(db_client, db_session, settings):
    # 9C P6: only the CSV masked; the screen showed raw questions, answers and comments.
    ws = await make_workspace(db_session, settings={"roll_number_pattern": r"AP\d{7}"})
    member = await make_active_user(db_session, ws)
    answer = await make_answer(
        db_session,
        ws,
        member,
        question="AP2211003 here, call 9876543210: fee?",
        content="Mail ravi@gmail.com [S1].",
        answer_type="not_found",
        created_at=NOW - H,
    )
    db_session.add(feedback(answer, member, "down", "wrong", "my email is x.y@gmail.com"))
    await db_session.flush()
    staff = await make_active_user(db_session, ws, role="staff")
    data = (await get_as(db_client, db_session, settings, staff, "/insights")).json()
    text = str(data)
    for raw in ("AP2211003", "9876543210", "ravi@gmail.com", "x.y@gmail.com"):
        assert raw not in text
    (row,) = data["thumbs_down_list"]
    assert row["question"] == "AP*****03 here, call 98******10: fee?"
    assert row["comment"] == "my email is x***@gmail.com"
    assert data["knowledge_gaps"][0]["question"] == row["question"]


async def test_previews_and_not_my_question_reasks_are_not_counted(db_client, db_session, settings):
    # 9G TR7 (only partly fixed in 9C2): a staff draft preview and a "Not my question" re-ask
    # are not student questions; they skewed every rate
    from tests.ask_helpers import ask, last

    ws = await make_workspace(db_session)
    member = await make_active_user(db_session, ws)
    staff = await make_active_user(db_session, ws, role="staff")
    await log_in(db_client, db_session, settings, member)
    _, first = await ask(db_client, "When is the hostel day?")
    await ask(
        db_client,
        "When is the hostel day?",
        skip_verified=True,
        conversation_id=last(first)["conversation_id"],
    )  # "Not my question"
    db_client.cookies.clear()
    await log_in(db_client, db_session, settings, staff)
    await ask(db_client, "Does the new draft answer this?", preview_drafts=True)
    data = (await db_client.get("/insights")).json()
    assert (data["questions"], data["answers"], data["not_found"]) == (1, 1, 1)
    rows = (await db_session.execute(select(Message.role, Message.origin))).all()
    assert sorted(o or "" for _, o in rows) == ["", "", "preview", "preview", "reask", "reask"]


async def test_a_member_cannot_hide_a_question_from_insights_with_preview_drafts(
    db_client, db_session, settings
):
    # Review P-BE1: preview_drafts is a staff option; for a member the search already ignores
    # it, and now the "preview" label (left out of Insights) ignores it too.
    from tests.ask_helpers import ask

    ws = await make_workspace(db_session)
    member = await make_active_user(db_session, ws)
    staff = await make_active_user(db_session, ws, role="staff")
    await log_in(db_client, db_session, settings, member)
    await ask(db_client, "When is the hostel day?", preview_drafts=True)
    rows = (await db_session.execute(select(Message.role, Message.origin))).all()
    assert [o for _, o in rows] == [None, None]
    db_client.cookies.clear()
    await log_in(db_client, db_session, settings, staff)
    data = (await db_client.get("/insights")).json()
    assert data["questions"] == 1
