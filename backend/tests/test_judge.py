"""The judge (SPEC H2): claims checked against the cited text, dev split only.

The case it must catch is the owner's 8A spot-check: the seed-grant answer turned
"8.00, or 7.00 with a Scopus paper" into "8.00 for UG, 7.00 for PG"."""

import pytest

from app.providers.fakes import FakeLLM
from evaluation.scripts.judge import (
    agreement,
    claims_of,
    condition_rule,
    dev_records,
    judge_answer,
    parse_verdict,
    source_sentences,
    worst,
)

# A seed-grant chunk as it is stored (OCR line wraps included); fictional college (9G).
SEED_TEXT = """1.1) Support will be extended to full-time registered UG and PG students at \
AskDesk Demo College
1.2) A student must have a minimum CGPA of 8.00 (without any backlog) at time of
application,
Must have a minimum CGPA of 7.00 (without any backlog) and published at least
one Scopus indexed journal paper from the research carried at AskDesk Demo College.
1,3) Students with a history of disciplinary actions shall not be eligible.
2. Financial Assistance: Category A: Individual Student: Maximum INR 25,000/
Category B: Group of Students (minimum 2): Maximum INR 50,000/"""
WRONG = "The minimum CGPA for the seed grant is 8.00 for UG students and 7.00 for PG students [S1]."
RIGHT = (
    "You need a minimum CGPA of 8.00 without any backlog, or 7.00 without any backlog and at "
    "least one Scopus indexed journal paper [S1]."
)


def record(content: str, *, answer_type: str = "answer", rid: str = "pilot-043") -> dict:
    return {
        "id": rid,
        "category": "abbreviation",
        "question": "min CGPA for seed grant?",
        "answer_type": answer_type,
        "content": content,
        "sources": [{"marker": "S1", "title": "Seed Grant (UG-PG)", "page": 1, "text": SEED_TEXT}],
    }


def test_the_rule_flags_the_seed_grant_condition_error():
    reason = condition_rule(WRONG, SEED_TEXT)
    assert reason is not None and "ug" in reason


async def test_the_judge_flags_the_seed_grant_answer_even_if_the_model_says_supported():
    llm = FakeLLM(["SUPPORTED\nlooks fine"] * 5)
    judged = await judge_answer(record(WRONG), llm)
    assert judged.verdict == "wrong_condition"
    assert judged.claims[0].by == "rule"
    assert llm.calls == []  # the rule decided; the model was not needed


async def test_a_correct_answer_goes_to_the_judge_model():
    llm = FakeLLM(["SUPPORTED\nthe source says 8.00 or 7.00 with a Scopus paper"])
    judged = await judge_answer(record(RIGHT), llm)
    assert judged.verdict == "supported"
    assert judged.claims[0].by == "judge"
    prompt = llm.calls[0][1]["content"]
    assert "Scopus indexed journal paper" in prompt
    assert "[S1]" not in prompt.split("Claim:")[1]  # markers are not part of the claim


async def test_the_model_can_find_a_wrong_condition_the_rule_cannot():
    claim = "Any student with a CGPA of 7.00 can apply [S1]."
    llm = FakeLLM(["WRONG_CONDITION\nthe Scopus paper condition is missing"])
    judged = await judge_answer(record(claim), llm)
    assert judged.verdict == "wrong_condition" and judged.claims[0].by == "judge"


@pytest.mark.parametrize(
    "claim",
    [
        "A group of students (minimum 2) can get at most INR 50,000 [S1].",
        "An individual student can get up to INR 25,000 [S1].",
        "UG and PG students can apply [S1].",
    ],
)
def test_the_rule_accepts_pairs_the_source_states(claim):
    assert condition_rule(claim, SEED_TEXT) is None


def test_abbreviations_do_not_cut_claims_or_source_sentences():
    assert claims_of("The fine is Rs. 2 per book per day [S1].") == [
        ("The fine is Rs. 2 per book per day [S1].", [1])
    ]
    row = "S. No.: 2., Programme / Semester: B. Tech 3rd Semester, From: 05.01.2027 (Tuesday)"
    claim = "The exams for B.Tech 3rd semester start on 05.01.2027 [S1]."
    assert condition_rule(claim, row) is None  # "B. Tech" and the date share one sentence


def test_wrapped_lines_are_one_sentence_and_list_items_are_not():
    sentences = source_sentences(SEED_TEXT)
    assert any("8.00" in s and "7.00" in s and "Scopus" in s for s in sentences)
    assert not any("UG" in s and "8.00" in s for s in sentences)


@pytest.mark.parametrize(
    ("reply", "verdict"),
    [
        ("SUPPORTED\nok", "supported"),
        ("**WRONG_CONDITION**\nadds PG", "wrong_condition"),
        ("Not supported.\nnot in the text", "not_supported"),
        ("NOT_SUPPORTED", "not_supported"),
        ("I think it is fine", "not_supported"),  # unclear counts against the answer
        ("", "not_supported"),
    ],
)
def test_parse_verdict(reply, verdict):
    assert parse_verdict(reply)[0] == verdict


def test_claims_skip_askdesk_notes_and_keep_markers():
    answer = (
        "Deepavali is on 29-09-2027 [S1]. It is a holiday [S2].\n\n"
        "Note: the document lists this date as Friday, but 29-09-2027 is a Wednesday. "
        "Please confirm with the office."
    )
    assert claims_of(answer) == [
        ("Deepavali is on 29-09-2027 [S1].", [1]),
        ("It is a holiday [S2].", [2]),
    ]


async def test_not_found_answers_are_not_judged():
    judged = await judge_answer(record("I couldn't find this.", answer_type="not_found"), None)
    assert judged.verdict == "n/a" and judged.claims == []


def test_worst_verdict_wins():
    assert worst(["supported", "not_supported"]) == "not_supported"
    assert worst(["not_supported", "wrong_condition"]) == "wrong_condition"
    assert worst(["supported"]) == "supported"
    assert worst([]) == "n/a"


def test_only_dev_rows_are_judged():
    records = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    splits = {"a": "dev", "b": "test"}
    assert dev_records(records, splits) == [{"id": "a"}]


def test_agreement_with_hand_grades():
    judged = {"a": "supported", "b": "wrong_condition", "c": "not_supported", "d": "n/a"}
    hand = {"a": "supported", "b": "not_supported", "c": "supported", "d": "supported"}
    result = agreement(judged, hand)
    assert result["rows"] == 3  # "n/a" rows are not counted
    assert result["exact"] == 33.3
    assert result["supported_vs_not"] == 66.7  # b: both say "not supported"
    assert result["disagree"] == ["b", "c"]
