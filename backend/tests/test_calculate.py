"""D100: the AI writes what to calculate, Python calculates (rag/generation/calculate.py)."""

import pytest

from app.services.rag.generation.calculate import can_calculate, fill_in


@pytest.mark.parametrize(
    ("tag", "result"),
    [
        ("{{calc: 40 - ceil(75% * 40)}}", "10"),
        ("{{calc: 45 - ceil(75% * 45)}}", "11"),
        ("{{calc: 48,673.85 - 5,894.90}}", "42,778.95"),
        ("{{calc: 8,014.65 - 2,283.45}}", "5,731.20"),
        ("{{calc: 99,980 + 20}}", "100,000"),
        ("{{calc: (100 - 80) / 80 * 100}}", "25"),
        ("{{calc: 0.1 + 0.2}}", "0.3"),
        ("{{days: 2026-08-03, 2026-11-30}}", "119 days (120 counting both dates)"),
        ("{{days: 30 November 2026, 03.08.2026}}", "119 days (120 counting both dates)"),
        ("{{days: 2026-08-03, 2026-08-04}}", "1 day (2 counting both dates)"),
        ("{{date: 2026-11-30 + 10}}", "10.12.2026 (Thursday)"),
        ("{{date: 2027-05-24 - 30 days}}", "24.04.2027 (Saturday)"),
        ("{{weekday: 30.10.2026}}", "Friday"),
    ],
)
def test_a_tag_becomes_its_result(tag, result):
    assert fill_in(f"It is {tag} [S1].") == f"It is {result} [S1]."


@pytest.mark.parametrize(
    "tag",
    [
        "{{calc: __import__('os').getcwd()}}",  # never code
        "{{calc: open('x')}}",
        "{{calc: 9 ** 9}}",
        "{{calc: fee * 2}}",
        "{{calc: 5 / 0}}",
        "{{days: 2026-08-03}}",
        "{{days: 31.02.2027, 01.03.2027}}",  # no such day
        "{{date: 2026-11-30}}",
        "{{weekday: soon}}",
    ],
)
def test_what_is_not_a_simple_calculation_is_refused(tag):
    assert not can_calculate(tag)
    assert fill_in(tag) == "(not calculated)"


def test_the_word_days_is_not_said_twice():
    assert fill_in("It is {{days: 2026-08-03, 2026-08-07}} days later.") == (
        "It is 4 days (5 counting both dates) later."
    )


def test_text_without_tags_is_unchanged():
    assert can_calculate("Pay 500 [S1].") and fill_in("Pay {500} [S1].") == "Pay {500} [S1]."
