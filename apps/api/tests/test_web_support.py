"""Small API features the web app needs (SPEC K1, K2): example questions in /me and
responses that are never cached."""

from app.api.auth import example_questions
from tests.auth_helpers import log_in, make_active_user, make_guest
from tests.factories import make_workspace


async def test_me_lists_the_workspace_example_questions(db_client, db_session, settings):
    ws = await make_workspace(
        db_session, settings={"example_questions": ["When is the exam?", "Library hours?"]}
    )
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    body = (await db_client.get("/me")).json()
    assert body["workspace"]["example_questions"] == ["When is the exam?", "Library hours?"]


async def test_guest_sees_the_demo_example_questions(db_client, db_session, settings):
    demo = await make_workspace(
        db_session, is_demo=True, settings={"example_questions": ["What are the fees?"]}
    )
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    body = (await db_client.get("/me")).json()
    assert body["workspace"]["example_questions"] == ["What are the fees?"]


async def test_no_example_questions_is_an_empty_list(db_client, db_session, settings):
    ws = await make_workspace(db_session)
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    assert (await db_client.get("/me")).json()["workspace"]["example_questions"] == []


class _Ws:
    def __init__(self, settings):
        self.settings = settings


def test_bad_example_question_settings_never_break_me():
    assert example_questions(_Ws({"example_questions": "not a list"})) == []
    assert example_questions(_Ws(None)) == []
    assert example_questions(_Ws({"example_questions": [1, None, "  ", " Ok? "]})) == ["Ok?"]
    many = example_questions(_Ws({"example_questions": [f"Q{i}" for i in range(20)]}))
    assert len(many) == 8  # 9E E4: one Try-these button per feature
    assert len(example_questions(_Ws({"example_questions": ["x" * 999]}))[0]) == 200


async def test_api_responses_are_never_stored(client):
    response = await client.get("/health")
    assert response.headers["cache-control"] == "no-store"


async def test_error_responses_are_never_stored(client):
    unauthorized = await client.get("/me")
    assert unauthorized.status_code == 401
    assert unauthorized.headers["cache-control"] == "no-store"
    csrf_failed = await client.post("/auth/logout")
    assert csrf_failed.status_code == 403
    assert csrf_failed.headers["cache-control"] == "no-store"


async def test_answer_stream_keeps_its_own_cache_header(db_client, db_session, settings):
    from tests.ask_helpers import ask

    ws = await make_workspace(db_session)
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    response, _ = await ask(db_client, "When is the exam?")
    assert response.headers["cache-control"] == "no-cache, no-store"


async def test_me_gives_the_roll_number_pattern_for_the_chat_warning(
    db_client, db_session, settings
):
    # SPEC I4: the chat warns before a question with a roll number (the B7 pattern).
    ws = await make_workspace(db_session, settings={"roll_number_pattern": r"AP\d{11}"})
    await log_in(db_client, db_session, settings, await make_active_user(db_session, ws))
    assert (await db_client.get("/me")).json()["workspace"]["roll_number_pattern"] == r"AP\d{11}"


def test_a_broken_or_missing_roll_pattern_is_not_sent():
    from app.api.auth import roll_number_pattern

    assert roll_number_pattern(_Ws({"roll_number_pattern": "AP(\\d"})) is None  # invalid
    assert roll_number_pattern(_Ws({"roll_number_pattern": "x" * 500})) is None  # too long
    assert roll_number_pattern(_Ws({"roll_number_pattern": 42})) is None
    assert roll_number_pattern(_Ws(None)) is None
