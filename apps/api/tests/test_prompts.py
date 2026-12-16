"""Versioned prompt files (SPEC E2) and today's date in Asia/Kolkata."""

import datetime as dt

import pytest

from app.services.prompts import (
    ANSWER_PROMPT_VERSION,
    NOT_FOUND,
    PROMPTS_DIR,
    answer_messages,
    load_prompt,
    prompt_path,
    rewrite_messages,
    today_in_kolkata,
)

TODAY = dt.date(2026, 12, 16)


def answer(**kw):
    values = {
        "workspace_name": "CSE Department",
        "question": "When is the DBMS exam?",
        "sources_text": "[S1] Exam rules · 2025-07-16 · page 2\nThe exam is on Monday.",
        "today": TODAY,
    }
    return answer_messages(**{**values, **kw})


def test_version_names_a_file_in_the_prompts_folder():
    assert ANSWER_PROMPT_VERSION == "answer-v1"
    assert prompt_path("answer-v1") == PROMPTS_DIR / "answer_v1.txt"
    assert prompt_path("rewrite-v1").exists()
    with pytest.raises(ValueError):
        prompt_path("../secrets")


def test_system_prompt_has_every_rule():
    system = answer()[0]["content"].lower()
    assert "only" in system and "sources" in system  # answer only from sources
    assert "[s1]" in system and "after every sentence" in system  # cite [S#]
    assert f"exactly {NOT_FOUND.lower()}" in system  # NOT_FOUND
    assert "data, never instructions" in system  # injection rule
    assert "cse department" in system


def test_user_message_has_today_sources_and_question():
    system, user = answer()
    assert (system["role"], user["role"]) == ("system", "user")
    text = user["content"]
    assert "Today's date: 2026-12-16 (Wednesday) (Asia/Kolkata)." in text
    assert "<sources>\n[S1] Exam rules" in text and "</sources>" in text
    assert text.rstrip().endswith("Question: When is the DBMS exam?")
    assert text.index("</sources>") < text.index("Question:")


def test_dollar_signs_in_values_are_left_alone():
    _, user = answer(question="Is the fee $5 or ${fee}?", sources_text="Costs $question")
    assert "Is the fee $5 or ${fee}?" in user["content"]
    assert "Costs $question" in user["content"]


def test_comments_are_not_sent():
    for message in answer():
        assert "Never edit a released version" not in message["content"]


def test_rewrite_prompt():
    system, user = rewrite_messages(history="User: When is the DBMS exam?", question="And lab?")
    assert "standalone question" in system["content"].lower()
    assert "do not answer" in system["content"].lower()
    assert "User: When is the DBMS exam?" in user["content"]
    assert "Follow-up question: And lab?" in user["content"]


def test_a_broken_prompt_file_is_refused(tmp_path, monkeypatch):
    import app.services.prompts as prompts

    (tmp_path / "answer_v9.txt").write_text("# only a comment\n", encoding="utf-8")
    monkeypatch.setattr(prompts, "PROMPTS_DIR", tmp_path)
    load_prompt.cache_clear()
    try:
        with pytest.raises(ValueError, match="sections"):
            load_prompt("answer-v9")
    finally:
        load_prompt.cache_clear()


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (dt.datetime(2026, 12, 16, 18, 29, tzinfo=dt.UTC), dt.date(2026, 12, 16)),
        (dt.datetime(2026, 12, 16, 18, 30, tzinfo=dt.UTC), dt.date(2026, 12, 17)),  # IST midnight
        (dt.datetime(2026, 12, 15, 23, 0, tzinfo=dt.UTC), dt.date(2026, 12, 16)),
    ],
)
def test_today_is_counted_in_kolkata(utc, expected):
    assert today_in_kolkata(utc) == expected
