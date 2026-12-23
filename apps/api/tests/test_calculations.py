"""D81: numbers and sums are checked by code (services/calculations.py)."""

from decimal import Decimal as D

import pytest

from app.services.calculations import (
    checked_sums,
    implied_sums,
    number_words,
    unknown_decimals,
    values_in,
)

KNOWN = values_in("5,894.90 48,673.85 450,000 6 7,405.50 18% 122,598.00 40 12")


@pytest.mark.parametrize(
    ("text", "results"),
    [
        ("48,673.85 \u2212 5,894.90 = 42,778.95", ["42,778.95"]),
        ("INR 48,673.85 lakh - INR 5,894.90 lakh = INR 42,778.95 lakh", ["42,778.95"]),
        ("6 units \u00d7 7,405.50 = 44,433.00", ["44,433.00"]),
        ("18% of 122,598.00 = 22,067.64", ["22,067.64"]),
        ("450,000 x 12 months = 5,400,000", ["5,400,000"]),
        ("(48,673.85 - 5,894.90) / 5,894.90 \u00d7 100 = 725.7%", ["725.7"]),
        ("(48,673.85 - 5,894.90) \u00f7 5,894.90 = 725.7%", ["725.7"]),
        ("**48,673.85** + **5,894.90** = **54,568.75**", ["54,568.75"]),
        ("6 / 40 = 0.15 = 15%", ["0.15", "15"]),
    ],
)
def test_right_sums_are_accepted(text, results):
    assert checked_sums(text, KNOWN).results == results


@pytest.mark.parametrize(
    "text",
    [
        "48,673.85 \u2212 5,894.90 = 42,777.95",  # wrong result
        "48,673.85 \u2212 5,000.00 = 43,673.85",  # an input no source has
        "18% of 122,598.00 = 22,167.64",
        "6 / 0 = 0",
        "AY 2025-26 = 1999",
    ],
)
def test_wrong_sums_are_not(text):
    assert checked_sums(text, KNOWN).results == []


def test_a_wrong_result_is_named():
    assert checked_sums("48,673.85 - 5,894.90 = 42,777.95", KNOWN).wrong == ["42,777.95"]


def test_a_change_without_its_working_needs_both_numbers_in_the_answer():
    stated = [D("5894.90"), D("48673.85")]
    assert implied_sums("so it increased by 42,778.95", stated) == ["42,778.95"]
    assert implied_sums("so it increased by 42,000.95", stated) == []
    assert implied_sums("the profit was 42,778.95", stated) == []  # says no change or total
    assert implied_sums("a difference of 15", [D(20), D(5)]) == []  # small: could be chance


def test_number_words_and_big_units():
    assert number_words("three years, twenty-one days and one month; one of the") == {3, 21, 1}
    assert D(4_200_000) in values_in("4.2 million") and D(1_500_000) in values_in("Rs. 15 lakh")


def test_a_decimal_must_be_a_number_of_the_source():
    known = values_in("Clause 9 of page 1. Grade 8.25 of 10")
    assert unknown_decimals("grade 9.1", known) == ["9.1"]
    assert unknown_decimals("grade 8.25 (about 8.3)", known) == []
    assert unknown_decimals("at 9.30 am on 03.12.2026", known) == []
