"""POST /ask: streamed answers with citations, not-found rules and saved messages
(SPEC D2-D4, E1-E4)."""

import re
import uuid

import pytest
from sqlalchemy import select

from app.models import Conversation, Message
from app.providers.base import EmbeddingError
from app.providers.fakes import FakeLLM
from app.services.answer import (
    CHECK_REMOVED_MESSAGE,
    LLM_DOWN_MESSAGE,
    NOT_FOUND_MESSAGE,
    STREAM_BROKEN_MESSAGE,
)
from tests.ask_helpers import (
    all_prompt_text,
    ask,
    last,
    names,
    shown_text,
    use_llm,
    use_llms,
)
from tests.auth_helpers import log_in, make_active_user, make_guest
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

EXAM = "The DBMS end semester exam is on 12 November 2025 in hall B."
LAB = "The DBMS lab exam is on 5 November 2025 in lab 3."
ANSWER = "The DBMS exam is on 12 November 2025 [S1]. It is in hall B [S1]."


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session, name="CSE Department")
    await make_doc_with_chunks(db_session, workspace, [EXAM, LAB], title="Exam rules")
    return workspace


@pytest.fixture
async def member(db_client, db_session, settings, ws):
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    return user


async def messages_of(session, conversation_id) -> list[Message]:
    rows = await session.execute(
        select(Message)
        .where(Message.conversation_id == uuid.UUID(conversation_id))
        .order_by(Message.created_at)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def test_answer_streams_meta_tokens_citations_done(app, db_client, member):
    use_llm(app, ANSWER, stream_chunk_size=5)
    response, events = await ask(db_client, "When is the DBMS exam?")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "no-cache" in response.headers["cache-control"]
    assert names(events)[0] == "meta" and names(events)[-1] == "done"
    assert set(names(events)) == {"meta", "token", "citation", "done"}
    assert shown_text(events) == ANSWER
    citations = [data for name, data in events if name == "citation"]
    assert len(citations) == 1  # S1 is reported once, as soon as it appears
    assert citations[0]["marker"] == "S1" and citations[0]["title"] == "Exam rules"
    done = last(events)
    assert done["answer_type"] == "answer"
    assert done["content"] == ANSWER
    assert done["citations"] == [c | {"shown": 1} for c in citations]  # 9G: + shown number
    assert (done["provider"], done["model"], done["prompt_version"]) == (
        "ollama",
        "qwen-fake",
        "answer-v8",
    )


async def test_the_answer_and_question_are_saved(app, db_client, db_session, member):
    use_llm(app, ANSWER)
    _, events = await ask(db_client, "  When is the DBMS exam?  ")
    meta, done = events[0][1], last(events)
    question, answer = await messages_of(db_session, done["conversation_id"])
    assert (question.role, question.content) == ("user", "When is the DBMS exam?")
    assert question.standalone_question == "When is the DBMS exam?"
    assert str(question.id) == meta["user_message_id"]
    assert str(answer.id) == done["message_id"]
    assert answer.role == "assistant" and answer.answer_type == "answer"
    assert answer.content == ANSWER
    assert answer.citations == done["citations"]
    assert answer.prompt_tokens > 50 and answer.completion_tokens > 5
    assert answer.latency_ms is not None and answer.latency_ms >= 0
    assert (answer.provider, answer.model, answer.prompt_version) == (
        "ollama",
        "qwen-fake",
        "answer-v8",
    )
    conversation = await db_session.get(Conversation, uuid.UUID(done["conversation_id"]))
    assert conversation.user_id == member.id
    assert conversation.title == "When is the DBMS exam?"


async def test_prompt_has_labelled_sources_date_and_question(app, db_client, member):
    llm = use_llm(app, ANSWER)
    await ask(db_client, "When is the DBMS exam?")
    system, user = llm.calls[0]
    assert "CSE Department" in system["content"]
    assert "[S1] Exam rules · 2025-07-16 · page 1\n" + EXAM in user["content"]
    assert "Today's date: " in user["content"] and "(Asia/Kolkata)" in user["content"]
    assert user["content"].rstrip().endswith("Question: When is the DBMS exam?")


async def test_ocr_sources_carry_the_scanned_text_note(app, db_client, db_session, ws, member):
    await make_doc_with_chunks(
        db_session, ws, ["Diwali holiday is on 20 October 2025."], title="Holidays", is_ocr=True
    )
    llm = use_llm(app, "Diwali is on 20 October 2025 [S1].")
    _, events = await ask(db_client, "When is the Diwali holiday?")
    assert "(scanned text, may contain small errors)" in all_prompt_text(llm)
    assert last(events)["citations"][0]["is_ocr"] is True


# --- not found (E3) ------------------------------------------------------------------------


async def test_weak_search_gives_not_found_without_an_llm_call(app, db_client, member):
    llm = use_llm(app, ANSWER)
    _, events = await ask(db_client, "Who won the cricket world cup?")
    assert names(events) == ["meta", "done"]
    assert last(events)["answer_type"] == "not_found"
    assert last(events)["content"].startswith(NOT_FOUND_MESSAGE)
    assert llm.calls == []


async def test_not_found_split_across_pieces_never_shows(app, db_client, db_session, member):
    use_llm(app, "NOT_FOUND", stream_chunk_size=2)  # "NO", "T_", "FO", "UN", "D"
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert shown_text(events) == ""
    done = last(events)
    assert done["answer_type"] == "not_found" and done["content"].startswith(NOT_FOUND_MESSAGE)
    (_, saved) = await messages_of(db_session, done["conversation_id"])
    assert saved.answer_type == "not_found"
    assert saved.provider == "ollama"  # the LLM was called, so it is recorded


async def test_answer_with_zero_valid_citations_is_not_found(app, db_client, member):
    use_llm(app, "The DBMS exam is on Monday [S7].")  # S7 was never shown
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert [d for n, d in events if n == "citation"] == []
    done = last(events)
    assert done["answer_type"] == "not_found"
    # the browser replaces the streamed text; D80: it doesn't claim the documents are silent
    assert done["content"] == CHECK_REMOVED_MESSAGE
    assert done["checks"]["reason"] == "no_citation"


async def test_invalid_markers_are_removed_from_the_saved_answer(app, db_client, member):
    use_llm(app, "It is on 12 November [S1][S9].")
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert last(events)["content"] == "It is on 12 November [S1]."
    assert [c["marker"] for c in last(events)["citations"]] == ["S1"]


# --- follow-ups (D3) -----------------------------------------------------------------------


async def test_follow_up_is_rewritten_and_searched(app, db_client, db_session, member):
    use_llm(app, ANSWER)
    _, first = await ask(db_client, "When is the DBMS exam?")
    conversation_id = last(first)["conversation_id"]
    llm = use_llm(app, "When is the DBMS lab exam?", "The lab exam is on 5 November [S1].")
    _, events = await ask(db_client, "and the lab one?", conversation_id=conversation_id)
    assert events[0][1]["standalone_question"] == "When is the DBMS lab exam?"
    rewrite_prompt = llm.calls[0][1]["content"]
    assert "User: When is the DBMS exam?" in rewrite_prompt
    assert "Assistant: " + ANSWER in rewrite_prompt
    assert llm.calls[1][1]["content"].rstrip().endswith("Question: When is the DBMS lab exam?")
    assert last(events)["conversation_id"] == conversation_id
    saved = await messages_of(db_session, conversation_id)
    assert [m.role for m in saved] == ["user", "assistant", "user", "assistant"]
    assert saved[2].content == "and the lab one?"
    assert saved[2].standalone_question == "When is the DBMS lab exam?"


async def test_rewrite_failure_uses_the_original_question(app, db_client, member):
    use_llm(app, ANSWER)
    _, first = await ask(db_client, "When is the DBMS exam?")
    broken = FakeLLM(["The lab exam is on 5 November [S1]."], provider="ollama", fail_times=1)
    use_llms(app, broken)
    _, events = await ask(
        db_client, "When is the DBMS lab exam?", conversation_id=last(first)["conversation_id"]
    )
    assert events[0][1]["standalone_question"] == "When is the DBMS lab exam?"
    assert last(events)["answer_type"] == "answer"


async def test_someone_elses_conversation_is_404(
    app, db_client, db_session, settings, ws, member, make_client
):
    use_llm(app, ANSWER, ANSWER)
    _, first = await ask(db_client, "When is the DBMS exam?")
    other = make_client()
    await log_in(other, db_session, settings, await make_active_user(db_session, ws))
    response, _ = await ask(other, "and the lab?", conversation_id=last(first)["conversation_id"])
    assert response.status_code == 404
    response, _ = await ask(db_client, "x", conversation_id=str(uuid.uuid4()))
    assert response.status_code == 404


# --- validation ----------------------------------------------------------------------------


BAD_QUESTIONS = [
    ("", "validation_error"),
    ("   ", "validation_error"),
    ("x" * 501, "question_too_long"),
]


@pytest.mark.parametrize(("question", "code"), BAD_QUESTIONS)
async def test_bad_questions_are_refused_before_streaming(app, db_client, member, question, code):
    llm = use_llm(app, ANSWER)
    response, _ = await ask(db_client, question)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code
    assert llm.calls == []


async def test_500_characters_is_allowed(app, db_client, member):
    use_llm(app, ANSWER)
    response, events = await ask(db_client, "DBMS exam " + "x" * 490)
    assert response.status_code == 200 and names(events)[-1] == "done"


async def test_anonymous_and_missing_csrf_are_refused(app, db_client, member):
    response = await db_client.post("/ask", json={"question": "When is the DBMS exam?"})
    assert response.status_code == 403  # no CSRF header
    db_client.cookies.clear()
    response, _ = await ask(db_client, "When is the DBMS exam?")
    assert response.status_code in (401, 403)


# --- providers failing (E1, E6) ------------------------------------------------------------


async def test_all_providers_failing_gives_a_friendly_error(app, db_client, db_session, member):
    use_llms(app, FakeLLM(provider="ollama", fail_times=9), FakeLLM(provider="groq", fail_times=9))
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert names(events) == ["meta", "error"]
    error = last(events)
    assert (error["code"], error["message"]) == ("llm_unavailable", LLM_DOWN_MESSAGE)
    (_, saved) = await messages_of(db_session, error["conversation_id"])
    assert saved.answer_type == "error" and saved.content == LLM_DOWN_MESSAGE


async def test_fallback_provider_answers_when_the_first_fails(app, db_client, member):
    use_llms(
        app,
        FakeLLM(provider="ollama", fail_times=9),
        FakeLLM([ANSWER], provider="groq", model="llama-3.1-8b-instant"),
        retries=1,
    )
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert (last(events)["provider"], last(events)["model"]) == ("groq", "llama-3.1-8b-instant")


async def test_stream_breaking_halfway_ends_with_an_error(app, db_client, db_session, member):
    use_llm(app, ANSWER, stream_chunk_size=4, fail_after_pieces=3)
    _, events = await ask(db_client, "When is the DBMS exam?")
    # 9C2 AN10: the tokens were spent: estimates are saved
    (_, saved) = await messages_of(db_session, last(events)["conversation_id"])
    assert saved.prompt_tokens and saved.prompt_tokens > 10 and saved.completion_tokens
    assert shown_text(events) == ANSWER[:12]
    assert names(events)[-1] == "error"
    assert (last(events)["code"], last(events)["message"]) == (
        "stream_broken",
        STREAM_BROKEN_MESSAGE,
    )


async def test_unexpected_failure_ends_with_an_error_event(
    app, db_client, db_session, member, monkeypatch
):
    import app.services.answer as answer_module

    async def broken_search(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(answer_module, "retrieve", broken_search)
    use_llm(app, ANSWER)
    response, events = await ask(db_client, "When is the DBMS exam?")
    assert response.status_code == 200
    assert names(events)[-1] == "error" and last(events)["code"] == "internal"
    assert "boom" not in response.text  # no internal details to the client
    # 9C2 AN1: the error is SAVED (this test passed before even when it wasn't)
    assert last(events)["message_id"]
    saved = await messages_of(db_session, last(events)["conversation_id"])
    assert [m.answer_type for m in saved if m.role == "assistant"] == ["error"]


async def test_embedding_failure_falls_back_to_keyword_search(app, db_client, member):
    class DownEmbedder:
        dim = 1024

        async def embed(self, texts):
            raise EmbeddingError("ollama down")

    app.state.embedder = DownEmbedder()
    use_llm(app, ANSWER)
    _, events = await ask(db_client, "DBMS exam hall")  # every word is in the chunk
    assert last(events)["answer_type"] == "answer"


# --- who sees what -------------------------------------------------------------------------


async def test_staff_preview_answers_from_drafts_members_cannot(
    app, db_client, db_session, settings, ws, make_client
):
    await make_doc_with_chunks(
        db_session, ws, ["Draft: the DBMS viva is on 20 November 2025."], status="draft"
    )
    staff_client = make_client()
    staff = await make_active_user(db_session, ws, role="staff")
    await log_in(staff_client, db_session, settings, staff)
    llm = use_llm(app, "The viva is on 20 November [S1].")
    _, events = await ask(staff_client, "When is the DBMS viva?", preview_drafts=True)
    assert "viva" in all_prompt_text(llm)
    assert last(events)["answer_type"] == "answer"

    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    llm = use_llm(app, "The viva is on 20 November [S1].")
    await ask(db_client, "When is the DBMS viva?", preview_drafts=True)
    assert "Draft: the DBMS viva" not in all_prompt_text(llm)


async def test_guest_can_ask_in_the_demo_workspace(app, db_client, db_session, settings):
    demo = await make_workspace(db_session, is_demo=True, name="Demo College")
    await make_doc_with_chunks(db_session, demo, [EXAM], title="Demo exam rules")
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    use_llm(app, ANSWER)
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert last(events)["answer_type"] == "answer"
    assert last(events)["citations"][0]["title"] == "Demo exam rules"


# --- PRIVACY RULE at the API level (E1) ----------------------------------------------------


async def test_private_workspace_never_reaches_gemini_through_ask(app, db_client, member):
    gemini = FakeLLM([ANSWER, ANSWER], provider="gemini")
    use_llms(app, FakeLLM(provider="ollama", fail_times=99), gemini)
    _, first = await ask(db_client, "When is the DBMS exam?")
    _, follow = await ask(
        db_client, "and the lab?", conversation_id=last(first)["conversation_id"]
    )  # the rewrite step too
    assert last(first)["code"] == "llm_unavailable"
    assert last(follow)["code"] == "llm_unavailable"
    assert gemini.calls == []


async def test_demo_workspace_may_use_gemini_as_fallback(app, db_client, db_session, settings):
    demo = await make_workspace(db_session, is_demo=True)
    await make_doc_with_chunks(db_session, demo, [EXAM])
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    gemini = FakeLLM([ANSWER], provider="gemini", model="gemini-2.0-flash")
    use_llms(app, FakeLLM(provider="ollama", fail_times=99), gemini)
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert last(events)["provider"] == "gemini"
    assert len(gemini.calls) == 1


async def test_prompt_version_comes_from_settings(app, db_client, db_session, member):
    app.state.settings = app.state.settings.model_copy(
        update={"ANSWER_PROMPT_VERSION": "answer-v1"}
    )
    llm = use_llm(app, ANSWER)
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert events[0][1]["prompt_version"] == "answer-v1"
    assert last(events)["prompt_version"] == "answer-v1"
    assert "Copy dates" not in llm.calls[0][0]["content"]  # the v1 system prompt was sent


# --- grounding check (owner's rule D) ------------------------------------------------------


async def test_a_sentence_with_a_made_up_number_is_dropped(app, db_client, db_session, member):
    use_llm(app, "The DBMS exam is on 12 November 2025 [S1]. It lasts 3 hours [S1].")
    _, events = await ask(db_client, "When is the DBMS exam?")
    done = last(events)
    assert done["answer_type"] == "answer"
    assert done["content"] == "The DBMS exam is on 12 November 2025 [S1]."
    assert done["checks"] == {
        "dropped_uncited": 0,
        "dropped_ungrounded": 1,
        "moved_citations": 0,
        "date_warnings": 0,  # DECISIONS D14
    }
    (_, saved) = await messages_of(db_session, done["conversation_id"])
    assert saved.content == done["content"]  # the saved answer is the checked one


async def test_uncited_sentences_are_dropped(app, db_client, member):
    use_llm(app, "It is on 12 November 2025 [S1]. The exam hall is large.")
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert last(events)["content"] == "It is on 12 November 2025 [S1]."
    assert last(events)["checks"] == {
        "dropped_uncited": 1,
        "dropped_ungrounded": 0,
        "moved_citations": 0,
        "date_warnings": 0,
    }


async def test_a_closing_citation_covers_its_paragraph(app, db_client, member):
    """Owner's Q8 decision: the citation at the end of a paragraph covers it."""
    use_llm(app, "The DBMS exam is not moved. It is on 12 November 2025. [S1]")
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert last(events)["content"] == "The DBMS exam is not moved. It is on 12 November 2025 [S1]."
    assert last(events)["checks"] == {
        "dropped_uncited": 0,
        "dropped_ungrounded": 0,
        "moved_citations": 0,
        "date_warnings": 0,
    }


async def test_nothing_grounded_left_is_not_found(app, db_client, member, caplog):
    use_llm(app, "The DBMS exam is on 14 December 2026 [S1].")
    with caplog.at_level("INFO"):
        _, events = await ask(db_client, "When is the DBMS exam?")
    logs = [r.msg for r in caplog.records if isinstance(r.msg, dict)]  # structlog event dicts
    done = last(events)
    assert done["answer_type"] == "not_found" and done["content"] == CHECK_REMOVED_MESSAGE
    assert done["checks"] == {
        "dropped_uncited": 0,
        "dropped_ungrounded": 1,
        "moved_citations": 0,
        "reason": "check_removed",  # D80
    }
    (dropped,) = [x for x in logs if x["event"] == "answer_checked"]
    assert dropped["dropped_ungrounded"] == 1
    # counts only: never the dropped text or its numbers (they may be personal data)
    assert set(dropped) <= {
        "event",
        "kept",
        "dropped_uncited",
        "dropped_ungrounded",
        "moved_citations",
        "request_id",
        "level",
        "logger",
        "timestamp",
    }


async def test_answer_markers_after_the_full_stop_are_tidied(app, db_client, member):
    use_llm(app, "The DBMS exam is on 12 November 2025. [S1]")
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert last(events)["content"] == "The DBMS exam is on 12 November 2025 [S1]."
    assert last(events)["checks"] == {
        "dropped_uncited": 0,
        "dropped_ungrounded": 0,
        "moved_citations": 0,
        "date_warnings": 0,
    }


# --- context: at most 2 chunks per document (owner, 2026-12-16) ----------------------------
# D81: the best documents are now read completely, so this rule holds for the search's own
# choice (READ_WHOLE_DOCUMENTS off), and the circular must keep its place in both cases.


@pytest.mark.parametrize(("whole", "rows_read"), [(False, 2), (True, 8)])
async def test_one_long_document_cannot_crowd_out_a_circular(
    app, db_client, db_session, ws, member, whole, rows_read
):
    """Q4 of the owner's run: the AY 2025-26 calendar took 5 of 8 places."""
    rows = [f"Last teaching day row {i}: DBMS exam calendar entry {i}." for i in range(1, 9)]
    await make_doc_with_chunks(db_session, ws, rows, title="Academic Calendar AY 2025-26")
    await make_doc_with_chunks(
        db_session,
        ws,
        ["Circular 10: the last teaching day is now 02 December 2026."],
        title="Circular 10",
    )
    app.state.settings = app.state.settings.model_copy(update={"READ_WHOLE_DOCUMENTS": whole})
    llm = use_llm(app, "The last teaching day is 02 December 2026 [S1].")
    await ask(db_client, "What is the last teaching day of the DBMS exam calendar?")
    prompt = all_prompt_text(llm)
    assert prompt.count("Academic Calendar AY 2025-26 ·") == rows_read
    assert "Circular 10 ·" in prompt
    if not whole:
        sources = llm.calls[0][1]["content"]
        assert 3 <= sum(line.startswith("[S") for line in sources.splitlines()) <= 8


async def test_the_cap_comes_from_settings(app, db_client, db_session, ws, member):
    rows = [f"Last teaching day row {i}: DBMS exam calendar entry {i}." for i in range(1, 9)]
    await make_doc_with_chunks(db_session, ws, rows, title="Academic Calendar AY 2025-26")
    app.state.settings = app.state.settings.model_copy(
        update={"CONTEXT_MAX_CHUNKS_PER_DOC": 4, "READ_WHOLE_DOCUMENTS": False}
    )
    llm = use_llm(app, "Row 1 [S1].")
    await ask(db_client, "What is the last teaching day of the DBMS exam calendar?")
    assert all_prompt_text(llm).count("Academic Calendar AY 2025-26 ·") == 4


# --- wording check: the citation follows the words (owner's Q2) ----------------------------


class CitesPageOne(FakeLLM):
    """Answers with page 4's words but cites whichever [S#] the prompt gave page 1 (Q2)."""

    def _next_reply(self, messages):
        super()._next_reply(messages)
        found = re.search(
            r"\[S(\d+)\] Student On-Duty Policy · \S+ · page 1\n", messages[-1]["content"]
        )
        assert found, "page 1 must be among the sources"
        return f"One week post the event. [S{found.group(1)}]"


async def test_a_citation_moves_to_the_page_the_words_are_on(
    app, db_client, db_session, ws, member
):
    await make_doc_with_chunks(
        db_session,
        ws,
        [  # page 1 and page 2 of the policy
            "The participants are required to submit the details at least a week in advance "
            "of the event. Post the event, all participants provide a supporting document.",
            "Students are required to submit the ODs latest by one week post the event.",
        ],
        title="Student On-Duty Policy",
    )
    use_llms(app, CitesPageOne(provider="ollama", model="qwen-fake"))
    _, events = await ask(db_client, "submit event")  # both pages match the keywords
    done = last(events)
    assert done["answer_type"] == "answer"
    ((marker, page),) = [(c["marker"], c["page"]) for c in done["citations"]]
    assert page == 2  # the page the words are on
    assert done["content"] == f"One week post the event [{marker}]."
    assert done["checks"]["moved_citations"] == 1


async def test_todays_date_is_trusted_only_for_relative_date_questions(
    app, db_client, member, monkeypatch
):
    # 9C C3: on 17 Dec 2026 an invented "ends on 17 December 2026 [S1]" passed the number
    # check because every number of today's date was trusted.
    import datetime as dt

    import app.services.answer as answer_module

    monkeypatch.setattr(answer_module, "today_in_kolkata", lambda: dt.date(2026, 12, 17))
    use_llm(app, "The DBMS exam ends on 17 December 2026 [S1].")
    _, events = await ask(db_client, "When does the DBMS exam end?")
    assert last(events)["answer_type"] == "not_found"  # the sentence was dropped
    use_llm(app, "Today is 17 December 2026; the DBMS exam is on 12 November 2025 [S1].")
    _, events = await ask(db_client, "Is the DBMS exam today?")
    assert last(events)["answer_type"] == "answer"  # "today" was resolved by AskDesk


async def test_an_answer_that_starts_with_the_words_not_found_is_kept(app, db_client, member):
    # 9C C6: only the NOT_FOUND token (or a bare "Not found.") means not found
    use_llm(app, "Not found in the lab rules, but the DBMS exam is on 12 November 2025 [S1].")
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert last(events)["answer_type"] == "answer"
    assert "12 November 2025" in last(events)["content"]


async def test_an_answer_from_the_backup_provider_says_so(app, db_client, member):
    # 9C C7: the weaker backup model answered: the chat shows a hint
    groq = FakeLLM(provider="groq", model="gpt-oss", fail_times=5)
    ollama = FakeLLM([ANSWER], provider="ollama", model="qwen-fake")
    use_llms(app, groq, ollama)
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert last(events)["provider"] == "ollama"
    assert last(events)["backup_provider"] is True
    use_llm(app, ANSWER)  # a chain with one provider: never "backup"
    _, events = await ask(db_client, "When is the DBMS exam?")
    assert last(events)["backup_provider"] is False


async def test_a_client_that_disconnects_mid_answer_still_gets_its_question_saved(
    db_session, settings, ws, member
):
    # 9C2 AN2: a phone that locks mid-answer used the quota; nothing was saved.
    import asyncio

    from app.models import Conversation, Message
    from app.providers.chain import LLMChain
    from app.services.answer import DISCONNECTED_MESSAGE, AskContext, answer_events
    from app.services.permissions import Viewer
    from tests.search_helpers import EMBEDDER

    class SlowLLM(FakeLLM):
        async def stream(self, messages, **options):
            yield "The DBMS exam "
            await asyncio.sleep(30)
            yield "is on 12 November [S1]."

    conversation = Conversation(workspace_id=ws.id, user_id=member.id, title="q")
    db_session.add(conversation)
    await db_session.flush()
    question = Message(
        workspace_id=ws.id,
        conversation_id=conversation.id,
        role="user",
        content="When is the DBMS exam?",
    )
    db_session.add(question)
    await db_session.commit()  # as /ask does before it streams
    conversation_id = str(conversation.id)
    ctx = AskContext(
        session=db_session,
        settings=settings,
        chain=LLMChain([SlowLLM(provider="ollama")], retries=0, backoff_seconds=0),
        embedder=EMBEDDER,
        viewer=Viewer(workspace_id=ws.id, role="member"),
        workspace=ws,
        conversation=conversation,
        user_message=question,
        history=[],
    )
    seen = []

    async def consume():
        async for event in answer_events(ctx):
            seen.append(event.name)

    task = asyncio.create_task(consume())
    for _ in range(200):
        await asyncio.sleep(0.01)
        if "token" in seen:
            break
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (_, saved) = await messages_of(db_session, conversation_id)
    assert saved.answer_type == "error" and saved.content == DISCONNECTED_MESSAGE


async def test_tell_me_an_off_topic_question_makes_no_llm_call(app, db_client, member):
    # 9C2 SE1: "Tell me ..." skipped the weak-search gate (it looked like a list question)
    llm = use_llm(app, ANSWER)
    _, events = await ask(db_client, "Tell me who won the cricket world cup")
    assert last(events)["answer_type"] in ("not_found", "clarify")
    assert llm.calls == []


async def test_not_found_says_what_was_searched(app, db_client, member):
    # 9C2 ST4: "exam postponed?" -> not "the bot doesn't know" but what it looked through
    use_llm(app, ANSWER)
    _, events = await ask(db_client, "Who won the cricket world cup?")
    content = last(events)["content"]
    assert content.startswith(NOT_FOUND_MESSAGE)
    assert "Searched 1 published document; the newest is Exam rules (16 Jul 2025)." in content


# --- 9E E2: personal records ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "kind"),
    [
        ("What is my attendance?", "personal"),
        ("meri attendance kitni hai", "personal"),
        ("Ravi's marks in DBMS", "refused"),
        ("phone number of student Arjun", "refused"),
    ],
)
async def test_personal_record_questions_get_a_fixed_reply_without_the_llm(
    app, db_client, db_session, member, question, kind
):
    from app.services.personal_records import reply_for

    llm = use_llm(app, ANSWER)
    response, events = await ask(db_client, question)
    assert response.status_code == 200
    assert [name for name, _ in events] == ["meta", "done"]
    done = last(events)
    assert (done["answer_type"], done["content"], done["citations"]) == (kind, reply_for(kind), [])
    assert llm.calls == []  # no rewrite, no answer: no quota used
    saved = await messages_of(db_session, done["conversation_id"])
    assert [m.answer_type for m in saved] == [None, kind]


async def test_staff_are_refused_other_peoples_records_too(app, db_client, db_session, ws):
    staff = await make_active_user(db_session, ws, role="staff")
    await log_in(db_client, db_session, app.state.settings, staff)
    llm = use_llm(app, ANSWER)
    _, events = await ask(db_client, "What is Priya's attendance?")
    assert last(events)["answer_type"] == "refused"
    assert llm.calls == []


async def test_a_rule_question_with_my_still_gets_an_answer(app, db_client, member):
    llm = use_llm(app, ANSWER)
    _, events = await ask(db_client, "Do I need my hall ticket for the DBMS exam in hall B?")
    assert last(events)["answer_type"] == "answer"
    assert llm.calls  # searched and answered normally


async def test_a_second_groq_model_answering_shows_the_backup_badge(app, db_client, member):
    # 9E E3: same provider, different model: still the backup, so the badge shows
    from app.providers.base import LLMNoRetry
    from tests.ask_helpers import use_llms

    class DailyLimit(FakeLLM):
        async def stream(self, messages, **options):
            self.calls.append(list(messages))
            raise LLMNoRetry("groq: daily limit reached", kind="daily_limit")
            yield ""  # pragma: no cover

    use_llms(
        app,
        DailyLimit(provider="groq", model="openai/gpt-oss-20b"),
        FakeLLM([ANSWER], provider="groq", model="openai/gpt-oss-120b"),
    )
    _, events = await ask(db_client, "When is the DBMS exam?")
    done = last(events)
    assert done["answer_type"] == "answer"
    assert done["backup_provider"] is True


@pytest.mark.parametrize(
    ("question", "offer"),
    [
        ("ravi ke marks kitne hai", True),  # close call: "ravi" might be a subject
        ("Kiran's phone number", False),  # clearly a person
        ("phone number of student Arjun", False),
    ],
)
async def test_a_close_call_refusal_offers_the_coordinator(db_client, member, question, offer):
    # 9G G-E2: only the Hinglish "<word> ke marks" pattern is unsure about the word
    _, events = await ask(db_client, question)
    done = last(events)
    assert done["answer_type"] == "refused"
    assert done.get("offer_coordinator", False) is offer


async def test_closing_the_page_mid_answer_saves_an_error_row_through_the_real_request(
    app, db_client, db_session, member
):
    # 9G G-AN2: proven real on 18 Dec (a user row, no assistant row, no "not saved" log). This
    # drives the real ASGI path: Starlette notices the disconnect and cancels the stream
    # through an anyio cancel scope, as a closed tab does.
    import asyncio
    import contextlib
    import json

    from starlette.requests import ClientDisconnect

    from app.providers.fakes import FakeLLM
    from app.services.answer import DISCONNECTED_MESSAGE
    from tests.auth_helpers import CSRF_COOKIE, CSRF_HEADER

    class SlowLLM(FakeLLM):
        async def stream(self, messages, **options):
            async for piece in super().stream(messages, **options):
                await asyncio.sleep(0.02)
                yield piece

    workspace_id = member.workspace_id  # read now: the save rolls the request session back
    use_llms(app, SlowLLM(["The DBMS exam is in hall B on 12 November 2025 [S1]. " * 6]))
    cookies = "; ".join(f"{k}={v}" for k, v in db_client.cookies.items())
    headers = [
        (b"host", b"test"),
        (b"content-type", b"application/json"),
        (b"cookie", cookies.encode()),
        (CSRF_HEADER.lower().encode(), db_client.cookies.get(CSRF_COOKIE).encode()),
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/ask",
        "raw_path": b"/ask",
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("test", 443),
    }
    body_sent, first_token = False, asyncio.Event()
    statuses: list[int] = []

    async def receive():
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {
                "type": "http.request",
                "body": json.dumps({"question": "When is the DBMS exam?"}).encode(),
            }
        await asyncio.Event().wait()  # uvicorn (ASGI 2.4): the disconnect shows up in send()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            statuses.append(message["status"])
        if message["type"] == "http.response.body" and first_token.is_set():
            raise OSError("client disconnected")  # what uvicorn's send does after a close
        if message["type"] == "http.response.body" and b"event: token" in message.get("body", b""):
            first_token.set()

    with contextlib.suppress(OSError, ClientDisconnect):  # the server gets these
        await asyncio.wait_for(app(scope, receive, send), timeout=20)
    assert statuses == [200] and first_token.is_set()
    rows = (
        (
            await db_session.execute(
                select(Message)
                .where(Message.workspace_id == workspace_id)
                .order_by(Message.created_at)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    assert [m.role for m in rows] == ["user", "assistant"]
    assert rows[1].answer_type == "error" and rows[1].content == DISCONNECTED_MESSAGE


async def test_a_provider_that_fails_before_showing_anything_falls_back_cleanly(
    app, db_client, member
):
    # 9G AN7 at the /ask level: the wiring (still_hidden) and the reset for the next provider
    first = FakeLLM(
        ["NOT_FOUND and more"], provider="groq", stream_chunk_size=6, fail_after_pieces=1
    )  # "NOT_FO" is held back by the gate: the reader saw nothing
    use_llms(app, first, FakeLLM([ANSWER], provider="ollama"))
    _, events = await ask(db_client, "When is the DBMS exam?")
    done = last(events)
    assert (done["answer_type"], done["provider"]) == ("answer", "ollama")
    assert done["content"] == ANSWER  # nothing of the first attempt is left
    assert "NOT_FO" not in shown_text(events)


async def test_the_students_own_count_is_trusted_in_a_worked_answer(
    app, db_client, db_session, member
):
    # 9G ST1 at the /ask level: "40" is only in the question; 30 and 10 are worked out
    from app.models import Workspace

    ws = await db_session.get(Workspace, member.workspace_id)
    await make_doc_with_chunks(
        db_session,
        ws,
        ["A student must attend at least 75% of the classes held in each course."],
        title="Attendance policy",
    )
    worked = "You must attend 75% of 40 = 30 classes [S1]."
    use_llm(app, worked)
    # like the e2e stack: fake embeddings have low similarities (this tests the number guard)
    app.state.settings = app.state.settings.model_copy(update={"SEARCH_MIN_SIMILARITY": 0.05})
    _, events = await ask(db_client, "40 classes held, how many can I miss?")
    done = last(events)
    assert done["answer_type"] == "answer", done["content"]
    assert "30 classes" in done["content"]


async def test_row_117_an_answer_worked_out_in_the_head_reaches_the_student(
    app, db_client, db_session, member
):
    # 9G Groq row 117: gpt-oss-20b answered right without showing the arithmetic, and the
    # number guard turned it into "not found"; "miss 30" (the known mistake) stays blocked
    from app.models import Workspace

    ws = await db_session.get(Workspace, member.workspace_id)
    await make_doc_with_chunks(
        db_session,
        ws,
        ["A student must attend at least 75% of the classes held in each course."],
        title="Attendance policy",
    )
    app.state.settings = app.state.settings.model_copy(update={"SEARCH_MIN_SIMILARITY": 0.05})
    use_llm(app, "40 classes mein 30 attend karne honge, to 10 miss kar sakta hai. [S1]")
    _, events = await ask(db_client, "40 classes hui, kitni miss kar sakta?")
    done = last(events)
    assert done["answer_type"] == "answer", done["content"]
    assert "10 miss" in done["content"]
    use_llm(app, "Aap 30 classes miss kar sakte ho [S1].")
    _, events = await ask(db_client, "40 classes hui, kitni miss kar sakta?")
    assert last(events)["answer_type"] == "not_found"


# --- reading further before "not found" (D81) ------------------------------------------------


async def long_document(db_session, ws) -> None:
    filler = " ".join(f"General remark {i} about the hostel handbook." for i in range(70))
    parts = [f"Hostel handbook part {n}. {filler}" for n in range(14)]
    parts[12] += " A lost hostel key costs 640 rupees."
    await make_doc_with_chunks(db_session, ws, parts, title="Hostel handbook")


async def test_not_found_reads_on_in_the_document_first(app, db_client, db_session, member, ws):
    await long_document(db_session, ws)
    llm = use_llm(app, "NOT_FOUND", "NOT_FOUND")
    _, events = await ask(db_client, "What does the hostel handbook say about the hostel?")
    assert last(events)["answer_type"] == "not_found"
    # D99: then the best few pieces may be asked once more, alone and with the short prompt
    first, second, *short = (c[-1]["content"] for c in llm.calls)
    assert len(short) <= 1
    pages = [set(re.findall(r"Hostel handbook part (\d+)\.", text)) for text in (first, second)]
    assert pages[0] and pages[1] and not pages[0] & pages[1]  # only unread parts, never twice


async def test_the_second_look_can_answer(app, db_client, db_session, member, ws):
    await long_document(db_session, ws)
    reply = "The hostel handbook has general remarks [S1]."
    use_llm(app, "NOT_FOUND", reply)
    _, events = await ask(db_client, "What does the hostel handbook say about the hostel?")
    done = last(events)
    assert done["answer_type"] == "answer" and done["content"] == reply
    assert "NOT_FOUND" not in shown_text(events)
    assert len(done["citations"]) == 1


async def test_a_document_read_completely_gets_no_second_call(app, db_client, member):
    llm = use_llm(app, "NOT_FOUND")
    await ask(db_client, "When is the DBMS exam?")
    assert len(llm.calls) == 1


async def test_when_the_second_look_fails_it_is_still_not_found(
    app, db_client, db_session, member, ws
):
    await long_document(db_session, ws)
    # the first call answers, every later one fails
    llm = FakeLLM(["NOT_FOUND"], provider="ollama")
    use_llms(app, llm)
    original = llm._next_reply

    def only_once(messages):
        llm._fail_times = 99 if llm.calls else 0
        return original(messages)

    llm._next_reply = only_once
    _, events = await ask(db_client, "What does the hostel handbook say about the hostel?")
    assert last(events)["answer_type"] == "not_found"  # not "the AI helper is not available"


PARTIAL = "The handbook has general remarks [S1].\n\nNot in the documents: the price of a lost key."
KEY_QUESTION = "What does the hostel handbook say about the hostel, and what about a lost key?"


@pytest.mark.parametrize("marker", ["[S1]", "【S1】"])
async def test_a_missing_part_is_looked_for_in_the_unread_pages(
    app, db_client, db_session, member, ws, marker
):
    await long_document(db_session, ws)
    llm = use_llm(app, PARTIAL, f"A lost hostel key costs 640 rupees {marker}.")
    _, events = await ask(db_client, KEY_QUESTION)
    done = last(events)
    assert len(llm.calls) == 2
    assert "Answer only this part: the price of a lost key" in llm.calls[1][-1]["content"]
    # both answers, and the second one's source under its own number
    general, key = done["content"].split("\n\n")
    assert general == "The handbook has general remarks [S1]."
    assert re.fullmatch(r"A lost hostel key costs 640 rupees \[S\d+\]\.", key)
    assert len(done["citations"]) == 2
    assert done["citations"][0]["chunk_id"] != done["citations"][1]["chunk_id"]
    assert shown_text(events) == PARTIAL  # the second reading is quiet; "done" replaces the text
    first, second = (c[-1]["content"] for c in llm.calls)
    parts = [set(re.findall(r"Hostel handbook part (\d+)\.", text)) for text in (first, second)]
    assert parts[1] and not parts[0] & parts[1]


@pytest.mark.parametrize("second", ["NOT_FOUND", PARTIAL, "No source mark here."])
async def test_the_first_answer_stays_when_reading_on_finds_nothing(
    app, db_client, db_session, member, ws, second
):
    await long_document(db_session, ws)
    llm = use_llm(app, PARTIAL, second)
    _, events = await ask(db_client, KEY_QUESTION)
    done = last(events)
    assert len(llm.calls) == 2 and done["answer_type"] == "answer"
    assert done["content"] == PARTIAL
    assert len(done["citations"]) == 1


@pytest.mark.parametrize("part", ["the date of the DBMS exam.", "<the DBMS exam date> [S1]"])
async def test_only_missing_parts_is_an_honest_not_found(app, db_client, member, part):
    """D86: the local AI wrote "Not in the documents: <...> [S1]"; the source marker made it look
    like an answer, and the brackets of the prompt reached the student."""
    use_llm(app, f"Not in the documents: {part}")
    _, events = await ask(db_client, "When is the DBMS exam?")
    done = last(events)
    assert done["answer_type"] == "not_found"
    assert "couldn't check my answer" not in done["content"]
    assert "<" not in done["content"]


@pytest.mark.parametrize(
    ("second", "shown"),
    [("The exam is on 12 November 2025 [S1].", "second"), ("No source mark.", "first")],
)
async def test_an_answer_cut_by_long_thinking_is_asked_again(app, db_client, member, second, shown):
    half = "The DBMS exam is on 12 November 2025 [S1]. It is in hall"
    llm = FakeLLM([half, second], provider="groq", cut_first=True)
    use_llms(app, llm)
    app.state.settings = app.state.settings.model_copy(update={"LLM_REASONING_EFFORT": "medium"})
    _, events = await ask(db_client, "When is the DBMS exam?")
    done = last(events)
    assert [o.get("reasoning_effort") for o in llm.stream_options] == ["medium", "none"]
    assert (done["content"] == second) is (shown == "second")
    assert "12 November 2025" in done["content"]
    assert "in hall" not in done["content"]  # an unfinished sentence is never shown
    assert ("cut short" in done["content"]) is (shown == "first")
