"""SPEC D5: keyword fallback. No chunk has every word -> an OR of the words, where a chunk
needs at least half of them; a partial match only opens the weak-search gate together with
a fair vector match. Off-topic questions stay weak (no LLM call)."""

import pytest

from app.services.authentication.permissions import Viewer
from app.services.rag.query.query_text import content_words, without_hinglish_stop_words
from app.services.rag.retrieval.search import SearchResult, any_word_query, hybrid_search, rrf_merge
from tests.factories import make_workspace
from tests.search_helpers import EMBEDDER, make_doc_with_chunks

NAME = "Welcome to Riverside College of Engineering, Hyderabad."
LIBRARY = "The library is open from 8 am to 10 pm on working days."
EXAM = "The DBMS end semester exam is on 12 November 2025 in hall B."


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [NAME, EXAM], title="Exam rules")
    await make_doc_with_chunks(db_session, workspace, [LIBRARY], title="Library guide")
    return workspace


async def search(session, settings, ws, question, *, role="member", use_vector=True, **kw):
    vector = EMBEDDER.vector(question) if use_vector else None
    viewer = Viewer(workspace_id=ws.id, role=role)
    return await hybrid_search(session, viewer, question, vector, settings=settings, **kw)


def test_any_word_query_quotes_every_word():
    assert any_word_query(["librari", "hour"]) == "'librari' | 'hour'"
    # quotes and backslashes are escaped: a word can't add tsquery operators
    assert any_word_query(["o'neil", "a\\b"]) == "'o''neil' | 'a\\\\b'"


def test_hinglish_function_words_are_dropped():
    assert content_words("library kab tak khuli rehti hai?") == ["library", "khuli", "rehti"]
    assert without_hinglish_stop_words("attendance kitna chahiye exam ke liye") == (
        "attendance exam"
    )
    assert content_words("main gate timings") == ["main", "gate", "timings"]  # English "main"


async def test_or_fallback_finds_a_chunk_with_some_of_the_words(db_session, settings, ws):
    # "hours" is in no chunk, so the AND query finds nothing; 2 of 3 words is enough
    result = await search(db_session, settings, ws, "library working hours", use_vector=False)
    assert [h.chunk.content for h in result.hits] == [LIBRARY]
    assert result.keyword_mode == "any" and result.keyword_count == 1


async def test_every_word_match_wins_and_skips_the_fallback(db_session, settings, ws):
    result = await search(db_session, settings, ws, "library working days", use_vector=False)
    assert result.keyword_mode == "all"


async def test_one_word_of_four_is_not_enough(db_session, settings, ws):
    # only "library" matches: 1 of 4 words < half
    result = await search(
        db_session, settings, ws, "library cricket football tennis", use_vector=False
    )
    assert result.hits == [] and result.keyword_mode is None


async def test_fallback_can_be_switched_off(db_session, settings, ws):
    off = settings.model_copy(update={"SEARCH_OR_FALLBACK": False})
    result = await search(db_session, off, ws, "library working hours", use_vector=False)
    assert result.hits == [] and result.keyword_mode is None


async def test_only_stop_words_match_nothing(db_session, settings, ws):
    result = await search(db_session, settings, ws, "kab hai kya the of", use_vector=False)
    assert result.hits == []


async def test_odd_input_does_not_break_the_or_query(db_session, settings, ws):
    for question in [
        "'; DROP TABLE chunks; --",
        "a & b | !c",
        "o'neil \\ (((",
        "\u2018curly\u2019",
    ]:
        result = await search(db_session, settings, ws, question, use_vector=False)
        assert isinstance(result.hits, list)


async def test_or_fallback_uses_the_permission_filter(db_session, settings, ws):
    await make_doc_with_chunks(
        db_session, ws, ["Secret draft: the placement viva list."], status="draft"
    )
    await make_doc_with_chunks(
        db_session, ws, ["Staff note: placement viva marks."], visibility="staff"
    )
    member = await search(db_session, settings, ws, "placement viva schedule", use_vector=False)
    assert member.hits == []  # D1: draft and staff-only chunks are never found
    staff = await search(
        db_session, settings, ws, "placement viva schedule", role="staff", use_vector=False
    )
    assert [h.chunk.content for h in staff.hits] == ["Staff note: placement viva marks."]


async def test_or_list_weight_zero_keeps_the_vector_ranking():
    class C:
        def __init__(self, i):
            self.id = i

    a, b, c = C("a"), C("b"), C("c")
    vector = [(a, "d", 0.6), (b, "d", 0.5)]
    keyword = [(b, "d"), (c, "d")]
    plain = rrf_merge(vector, keyword, k=60, top_n=None, keyword_weight=0.0)
    assert [h.chunk.id for h in plain] == ["a", "b", "c"]  # keyword-only hit still listed
    weighted = rrf_merge(vector, keyword, k=60, top_n=None, keyword_weight=1.0)
    assert [h.chunk.id for h in weighted] == ["b", "a", "c"]


@pytest.mark.parametrize(
    ("mode", "best", "weak"),
    [
        ("all", 0.1, False),  # every word matched: strong whatever the vector says
        ("any", 0.45, False),  # some words + a fair vector match
        ("any", 0.30, True),  # some words but an unrelated meaning ("world cup")
        ("any", None, True),  # no vector at all
        ("any", 0.55, False),  # a close vector match is enough on its own
    ],
)
def test_partial_matches_need_a_fair_vector_match(mode, best, weak):
    result = SearchResult(
        hits=["x"],  # type: ignore[list-item]
        vector_count=1,
        keyword_count=1,
        best_similarity=best,
        keyword_mode=mode,
    )
    assert result.is_weak(0.50, any_min_similarity=0.40) is weak


# 9F Part 3: "difference between OD and ML" was weak although the attendance policy explains
# both: "difference" is in no circular, so only the half-of-the-words fallback matched, and
# its vector match (0.341 with bge-m3) was just under the 0.35 bar. Words that only frame a
# comparison or an explanation are not words a document must contain.
LEAVE = "On-duty (OD) days count as present. Medical leave (ML) is not counted as present."


async def test_comparison_words_are_not_required_in_the_document(db_session, settings):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, workspace, [LEAVE], title="Attendance policy")
    for question in (
        "difference between OD and ML",
        "OD vs ML",
        "compare OD and ML",
        "explain the meaning of OD and ML",
    ):
        result = await search(db_session, settings, workspace, question, use_vector=False)
        assert result.keyword_mode == "all", question
        assert [h.chunk.content for h in result.hits] == [LEAVE], question


def test_frame_words_are_dropped_but_a_question_of_only_them_is_kept():
    from app.services.rag.query.query_text import without_frame_words

    assert without_frame_words("difference between OD and ML") == "between OD and ML"
    assert without_frame_words("What does OD mean? explain") == "What does OD mean?"
    assert without_frame_words("difference vs comparison") == "difference vs comparison"
