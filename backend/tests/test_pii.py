"""Personal-data detection (SPEC B7)."""

import json

import pytest

from app.services.rag.preprocessing.pii import compile_roll_pattern, find_personal_data, mask

ROLL = compile_roll_pattern(r"AP\d{11}")


@pytest.mark.parametrize(
    "phone",
    [
        "9876543210",
        "98765 43210",
        "98765-43210",
        "+919876543210",
        "+91 9876543210",
        "+91-9876543210",
        "+91 98765 43210",
        "+91-98765-43210",
    ],
)
def test_indian_mobile_numbers_are_found(phone):
    found = find_personal_data([(1, f"Call {phone} for help.")])
    assert found and found["counts"]["phone"] == 1


@pytest.mark.parametrize(
    "text",
    [
        "The fee is 12345 rupees.",
        "Pin code 522240.",
        "Account 1234567890",  # starts with 1: not a mobile number
        "Order 987654321012345",  # too long
        "Room 101, year 2025.",
        # Bug A: calendar grid rows were joined into "phone numbers".
        "Mon 4 11 18 25 1 8 15 22",
        "Tue 5 12 19 26 2 9 16 23 30",
        "Sun 6 13 20 27 3 10 17 24 31 7 14 21 28",
        "Week 6 7 8 9 10 11 12 13 14 15",
        # More than one separator, or separators in other places.
        "987 654 3210",
        "98 76 54 32 10",
        "9876-543-210",
    ],
)
def test_other_numbers_are_not_phones(text):
    assert find_personal_data([(1, text)]) is None


def test_calendar_page_with_one_real_phone_counts_one():
    page = "Mon 4 11 18 25 1 8 15 22\nTue 5 12 19 26 2 9 16 23\nHelp desk: 98765 43210"
    assert find_personal_data([(1, page)])["counts"]["phone"] == 1


def test_emails_are_found_and_masked():
    found = find_personal_data([(2, "Write to ravi.kumar@college.edu today.")])
    assert found == {
        "counts": {"phone": 0, "email": 1, "roll_number": 0},
        "samples": [{"kind": "email", "page": 2, "masked": "r***@college.edu"}],
    }


def test_roll_numbers_use_the_workspace_pattern():
    text = "Absent: AP21110010001, AP21110010002."
    assert find_personal_data([(1, text)]) is None  # no pattern set: not detected
    found = find_personal_data([(1, text)], ROLL)
    assert found["counts"]["roll_number"] == 2
    assert found["samples"][0]["masked"] == "AP*********01"


def test_full_values_are_never_stored():
    text = "Ravi 9876543210 ravi@college.edu AP21110010001"
    stored = json.dumps(find_personal_data([(1, text)], ROLL))
    for value in ("9876543210", "ravi@college.edu", "AP21110010001"):
        assert value not in stored


def test_samples_are_limited_but_counts_are_complete():
    text = " ".join(f"98765432{i:02d}" for i in range(20))
    found = find_personal_data([(1, text)])
    assert found["counts"]["phone"] == 20
    assert len(found["samples"]) == 5


def test_digits_inside_an_email_are_not_also_a_phone():
    found = find_personal_data([(1, "9876543210@college.edu")])
    assert found["counts"] == {"phone": 0, "email": 1, "roll_number": 0}


@pytest.mark.parametrize("bad", ["(unclosed", "", None, 42, "x" * 500])
def test_bad_or_missing_patterns_are_ignored(bad):
    assert compile_roll_pattern(bad) is None


def test_mask_short_values():
    assert mask("roll_number", "AB1") == "***"
    assert mask("phone", "98765 43210") == "98******10"
