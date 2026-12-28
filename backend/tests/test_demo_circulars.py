"""9E E4: the demo circulars are fictional, every date has its real weekday, every page says it
is fictional, and the Try-these answers match the documents."""

import datetime as dt
import json
import os
import re
from pathlib import Path

import pdfplumber
import pytest

from scripts import demo_circulars as c
from scripts import make_demo_docs

API_DIR = Path(__file__).resolve().parents[1]
DEMO_DOCS = API_DIR.parent / "database" / "seeds" / "demo_docs"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
PAIR = re.compile(
    r"(\d{2})[.-](\d{2})[.-](\d{4})\s*(?:to\s*)?\(?\s*(" + "|".join(DAYS) + r")", re.I
)
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
LONG = re.compile(r"(\d{1,2}) (" + MONTHS + r") (\d{4}) \((" + "|".join(DAYS) + r")\)")
REAL_NAMES = re.compile(r"SRM|University-AP|Amaravati|Andhra|Mangalagiri|@", re.I)


def test_every_dated_row_has_its_real_weekday():
    for label, date in c.all_dated_rows():
        assert c.day(date) == c.d(date).strftime("%A"), label
    assert c.day(c.UGADI_PRINTED) != c.day(c.UGADI_CORRECT)  # the corrigendum changes the day too


def test_try_these_answers_name_the_right_weekdays():
    for item in c.TRY_THESE:
        for dd, month, yyyy, wd in LONG.findall(item["answer"]):
            real = dt.datetime.strptime(f"{dd} {month} {yyyy}", "%d %B %Y").strftime("%A")
            assert real == wd, (item["question"], dd, month, yyyy, wd)


def test_try_these_cover_six_to_eight_features_and_known_documents():
    assert 6 <= len(c.TRY_THESE) <= 8
    files = {d["file"] for d in make_demo_docs.manifest()["documents"]}
    for item in c.TRY_THESE:
        assert set(item["sources"]) <= files, item["question"]
    assert len({t["feature"] for t in c.TRY_THESE}) >= 6


def test_nothing_real_in_the_content():
    text = json.dumps(make_demo_docs.manifest()) + json.dumps(c.TRY_THESE) + " ".join(c.BUS_LINES)
    assert not REAL_NAMES.search(text)
    assert c.COLLEGE == "ASKDESK DEMO COLLEGE"


def _committed() -> Path | None:
    for candidate in (os.environ.get("DEMO_DOCS_DIR"), DEMO_DOCS):
        if candidate and (Path(candidate) / "demo_docs.json").is_file():
            return Path(candidate)
    return None


@pytest.mark.parametrize("item", c.NEW_DOCS, ids=lambda i: i["file"])
def test_committed_circulars(item):
    folder = _committed()
    if folder is None:
        pytest.skip("demo_docs/ is not mounted here")
    with pdfplumber.open(folder / item["file"]) as pdf:
        pages = [p.extract_text() or "" for p in pdf.pages]
    if item["file"] == "bus-timings-2026.pdf":
        assert all(not t.strip() for t in pages)  # a scan: text only through OCR
        return
    for number, text in enumerate(pages, 1):
        assert "Fictional document for the AskDesk demo" in text, (item["file"], number)
    flat = re.sub(r"\s+", " ", "\n".join(pages))
    assert not REAL_NAMES.search(flat)
    assert "ASKDESK DEMO COLLEGE" in flat
    pairs = PAIR.findall(flat)
    for dd, mm, yyyy, wd in pairs:
        real = dt.date(int(yyyy), int(mm), int(dd)).strftime("%A")
        assert real.lower() == wd.lower(), (item["file"], f"{dd}.{mm}.{yyyy}", wd)
    if item["file"] != "attendance-policy-2026-27.pdf":
        assert pairs, f"{item['file']}: no date + weekday pairs found"
