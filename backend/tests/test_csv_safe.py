"""CSV injection (SPEC G3): cells that a spreadsheet would run as a formula are escaped."""

import csv
import io

import pytest

from app.services.csv_safe import safe_cell, to_csv


@pytest.mark.parametrize(
    "value",
    [
        '=HYPERLINK("http://evil.example","click")',
        "+91 98765 43210",
        "-2+3",
        "@SUM(A1:A2)",
        "\t=1+1",
        "\r=1+1",
    ],
)
def test_formula_like_cells_get_an_apostrophe(value):
    assert safe_cell(value) == "'" + value


@pytest.mark.parametrize("value", ["When is the exam?", "45 minutes", "a=b", "", "Rs. -"])
def test_normal_cells_are_unchanged(value):
    assert safe_cell(value) == value


def test_none_is_an_empty_cell():
    assert safe_cell(None) == ""


def test_to_csv_quotes_and_escapes_every_cell():
    text = to_csv(["id", "=note"], [["1", 'say "hi", then =1+1'], ["2", "=1+1"]])
    rows = list(csv.reader(io.StringIO(text)))
    assert rows == [["id", "'=note"], ["1", 'say "hi", then =1+1'], ["2", "'=1+1"]]
