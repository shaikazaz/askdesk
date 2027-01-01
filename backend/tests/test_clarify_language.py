"""SPEC D11 (answer in the asker's language) and D12 (clarify a vague question; closest
documents instead of a dead-end "not found")."""

import uuid

import pytest
from sqlalchemy import text

from app.services.rag.query.clarify import clarify_message, closest_documents, is_vague
from app.services.rag.query.language import detect_language, language_note
from app.services.rag.retrieval.search import SearchHit
from tests.ask_helpers import all_prompt_text, ask, last, use_llm
from tests.auth_helpers import log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

# --- D11 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "language"),
    [
        ("What is the minimum attendance?", "en"),
        ("attendance kitna chahiye exam likhne ke liye?", "hinglish"),
        ("diwali ki chutti kab hai?", "hinglish"),
        ("Is it to the hall or the lab?", "en"),  # "to", "the" are English
        ("పరీక్షలు ఎప్పుడు?", "te"),
        ("परीक्षा कब है?", "hindi"),
        ("OD kab tak submit karna hai", "hinglish"),
    ],
)
def test_detect_language(question, language):
    assert detect_language(question) == language


def test_the_note_names_the_language_and_keeps_facts_exact():
    note = language_note("convocation kab hai aur kahan?")
    assert "Hinglish" in note and "[S#] markers" in note
    assert language_note("When is the convocation?") is None


# --- D12 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "vague"),
    [
        ("exam?", True),
        ("holiday list", True),
        ("what about phones", True),
        ("fee kab hai", True),  # Hinglish filler words don't count
        ("attendance rule", True),  # generic words don't count
        ("exam timing", True),
        ("When is the DBMS exam?", False),  # two real content words
        ("which is our university name", False),
        ("holidays 2027", False),  # a number makes it specific
        ("minimum attendance for exams", False),
    ],
)
def test_vague_questions(question, vague):
    assert is_vague(question) is vague


class _C:
    def __init__(self, page=1):
        self.id = uuid.uuid4()
        self.page = page


class _D:
    def __init__(self, title):
        self.id = uuid.uuid4()
        self.title = title
        self.doc_date = None


def test_closest_documents_are_distinct_close_and_at_most_three():
    a, b, c, d = _D("Exam rules"), _D("Library"), _D("Fees"), _D("Holidays")
    hits = [
        SearchHit(_C(), a, 1, 1, None, 0.62),
        SearchHit(_C(2), a, 1, 2, None, 0.60),  # same document again
        SearchHit(_C(), b, 1, 3, None, 0.55),
        SearchHit(_C(), c, 1, None, 1, None),  # keyword only: no similarity
        SearchHit(_C(), d, 1, 4, None, 0.45),
        SearchHit(_C(), _D("Far"), 1, 5, None, 0.20),  # too far
    ]
    found = closest_documents(hits, min_similarity=0.40)
    assert [s["title"] for s in found] == ["Exam rules", "Library", "Holidays"]
    assert set(found[0]) == {"document_id", "chunk_id", "title", "doc_date", "page"}
    assert closest_documents(hits, min_similarity=0.9) == []


def test_clarify_message_points_to_the_document_buttons():
    # 9D ST14: the documents are listed once, as buttons (suggestions), not in the text too
    message = clarify_message([{"title": "Exam rules"}, {"title": "Library"}])
    assert "Exam rules" not in message and "documents below" in message and "ask again" in message


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session, name="CSE Department")
    await make_doc_with_chunks(
        db_session,
        workspace,
        ["The DBMS end semester exam is on 12 November 2025 in hall B."],
        title="Exam rules",
    )
    await make_doc_with_chunks(
        db_session,
        workspace,
        ["The DBMS lab exam is on 5 November 2025 in lab 3."],
        title="Lab exam notice",
    )
    return workspace


@pytest.fixture
async def member(db_client, db_session, settings, ws):
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    return user


async def test_a_vague_question_gets_a_clarifying_question(app, db_client, member):
    app.state.settings.SUGGEST_MIN_SIMILARITY = 0.0  # the fake embedder's scores are low
    try:
        use_llm(app, "NOT_FOUND")
        _, events = await ask(db_client, "exam?")
    finally:
        app.state.settings.SUGGEST_MIN_SIMILARITY = 0.40
    done = last(events)
    assert done["answer_type"] == "clarify"
    titles = {s["title"] for s in done["suggestions"]}
    assert titles == {"Exam rules", "Lab exam notice"}
    assert "documents below" in done["content"]  # 9D ST14: listed once, as buttons


async def test_not_found_shows_the_closest_documents(app, db_client, member):
    app.state.settings.SUGGEST_MIN_SIMILARITY = 0.0
    try:
        use_llm(app, "NOT_FOUND")
        _, events = await ask(db_client, "When is the DBMS viva exam for 2025 students?")
    finally:
        app.state.settings.SUGGEST_MIN_SIMILARITY = 0.40
    done = last(events)
    assert done["answer_type"] == "not_found"
    assert done["suggestions"] and done["suggestions"][0]["title"] in {
        "Exam rules",
        "Lab exam notice",
    }


async def test_off_topic_questions_get_no_suggestions(app, db_client, member):
    _, events = await ask(db_client, "Who won the cricket world cup?")
    done = last(events)
    assert done["answer_type"] == "not_found" and "suggestions" not in done


async def test_suggestions_never_include_hidden_documents(app, db_client, db_session, member, ws):
    await make_doc_with_chunks(
        db_session, ws, ["Draft: DBMS exam seating plan."], title="Seating draft", status="draft"
    )
    await make_doc_with_chunks(
        db_session, ws, ["Staff: DBMS exam invigilators."], title="Invigilators", visibility="staff"
    )
    app.state.settings.SUGGEST_MIN_SIMILARITY = 0.0
    try:
        use_llm(app, "NOT_FOUND")
        _, events = await ask(db_client, "exam?")
    finally:
        app.state.settings.SUGGEST_MIN_SIMILARITY = 0.40
    titles = {s["title"] for s in last(events).get("suggestions", [])}
    assert titles and not titles & {"Seating draft", "Invigilators"}  # SPEC D1


async def test_the_model_is_told_to_answer_in_hinglish(app, db_client, member):
    app.state.settings.SEARCH_MIN_SIMILARITY_ANY = 0.0  # the fake embedder's scores are low
    try:
        llm = use_llm(app, "DBMS exam 12 November 2025 ko hai [S1].")
        _, events = await ask(db_client, "DBMS exam kab hai?")
    finally:
        app.state.settings.SEARCH_MIN_SIMILARITY_ANY = 0.40
    assert last(events)["answer_type"] == "answer"
    assert "The question is in Hinglish" in all_prompt_text(llm)


async def test_clarify_is_a_valid_answer_type_in_the_database(db_session):
    # migration 0007: the CHECK constraint accepts 'clarify' and still refuses others
    constraint = await db_session.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_messages_answer_type'"
        )
    )
    assert "'clarify'" in constraint and "'answer'" in constraint
