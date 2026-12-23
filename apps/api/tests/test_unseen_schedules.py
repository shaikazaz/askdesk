"""D86: random schedules, written to real PDF bytes and read back, with questions whose answers
the generator knows. This checks the whole way without an AI: PDF -> table rows -> facts ->
answer. A seed picks the world, the column names, their order, the dates and where the page
breaks. What the plan cannot do must stay unanswered, never wrong."""

import datetime as dt
import random
from types import SimpleNamespace

import pytest

from app.ingest.chunking import chunk_blocks
from app.ingest.parsing import parse_pdf
from app.services.date_audit import audit
from app.services.evidence import gather
from app.services.rows import rows_of
from app.services.search import SearchHit
from tests.fixture_builder import Grid, Para, build_pdf

WORLDS = [
    ("Hospital Audit Plan", "HYG", "Ward inspection", "Nurse training", "Budget approval"),
    ("Factory Maintenance Plan", "MNT", "Boiler overhaul", "Forklift course", "Spare parts order"),
    ("Museum Season Plan", "EXH", "Sculpture loan", "Guide briefing", "Catalogue printing"),
    ("Railway Works Plan", "TRK", "Bridge survey", "Signal upgrade", "Platform repair"),
]
HEADS = [
    ("Activity", "Date", "Day"),
    ("Milestone", "Scheduled on", "Weekday"),
    ("Work", "When", "Day"),
]
SEEDS = range(24)


def written(day: dt.date, style: int) -> str:
    return f"{day:%d.%m.%Y}" if style else f"{day:%d-%m-%Y}"


class Schedule:
    def __init__(self, seed: int) -> None:
        r = self.r = random.Random(seed)  # noqa: S311
        self.title, self.code, *self.works = r.choice(WORLDS)
        self.style = r.randrange(2)
        self.year = r.randint(2024, 2034)
        names = [f"Last date to submit {self.code}-{n} report" for n in (1, 2, 3)]
        names += [f"Commencement of {self.works[0]}", f"Completion of {self.works[1]}"]
        names += [f"Publication of {self.works[2]} result", "Site visit", "Fire drill"]
        r.shuffle(names)
        day = dt.date(self.year, r.randint(1, 3), r.randint(1, 28))
        self.days: dict[str, dt.date] = {}
        for name in names:
            self.days[name] = day
            day += dt.timedelta(days=r.randint(4, 24))
        self.head = r.choice(HEADS)

    def rows(self) -> list[list[str]]:
        return [[n, written(d, self.style), f"{d:%A}"] for n, d in self.days.items()]

    def pdf(self, rows=None) -> bytes:
        rows, cut = rows or self.rows(), self.r.randint(3, 6)
        grid = {"col_width": 170, "size": 8}
        first = [Para(self.title, 16, bold=True), Grid([list(self.head), *rows[:cut]], **grid)]
        again = [list(self.head)] if self.r.random() < 0.5 else []
        return build_pdf([first, [Grid([*again, *rows[cut:]], **grid)]])

    def pieces(self, rows=None) -> dict:
        blocks = parse_pdf(self.pdf(rows)).blocks
        doc = SimpleNamespace(id=self.title, title=self.title, doc_date=dt.date(self.year, 1, 1))
        return {
            doc.id: [
                SearchHit(
                    SimpleNamespace(id=i, content=c.content, page=c.page, section=c.section,
                                    is_ocr=False, chunk_index=i),
                    doc, 0.0, None, None, None,
                )
                for i, c in enumerate(chunk_blocks(blocks))
            ]
        }  # fmt: skip

    def answer(self, question: str, rows=None):
        evidence = gather(question, self.pieces(rows), years=None, also=[question])
        if not evidence.direct or not evidence.plan:
            return None
        plan = evidence.plan
        return plan.answer({r.hit.chunk.id: r.hit.chunk.page for r in plan.rows()})


@pytest.mark.parametrize("seed", SEEDS)
def test_every_row_is_read_with_its_own_date(seed):
    s = Schedule(seed)
    (hits,) = s.pieces().values()
    read = {r.name: r.day for r in rows_of(hits) if r.cells}
    assert read == s.days


@pytest.mark.parametrize("seed", SEEDS)
def test_all_deadlines(seed):
    s = Schedule(seed)
    text = s.answer(f"List all {s.code} report deadlines in order.")
    expected = sorted(d for n, d in s.days.items() if s.code in n)
    assert text is not None
    lines = [line for line in text.split("\n") if line.startswith("- ")]
    assert len(lines) == 3
    for line, day in zip(lines, expected, strict=True):
        assert written(day, s.style) in line


@pytest.mark.parametrize("seed", SEEDS)
def test_two_facts_in_other_words(seed):
    s = Schedule(seed)
    text = s.answer(
        f"When does the {s.works[0].lower()} start and when is the {s.works[2].lower()} "
        "result announced?"
    )
    assert text is not None
    assert text.count("\n- ") + text.startswith("- ") == 2
    assert written(s.days[f"Commencement of {s.works[0]}"], s.style) in text
    assert written(s.days[f"Publication of {s.works[2]} result"], s.style) in text


@pytest.mark.parametrize("seed", SEEDS)
def test_a_fact_that_is_not_there_is_never_answered_by_code(seed):
    s = Schedule(seed)
    for question in (
        f"List the {s.code}-1 and {s.code}-7 report deadlines.",
        f"When does the {s.works[0].lower()} start and when is the canteen closed?",
        f"When does the {s.works[0].lower()} end and when is the fire drill?",  # only its start
        f"Who approves the {s.code}-1 report before the deadline?",
        f"What does the {s.works[0].lower()} cost?",
    ):
        assert s.answer(question) is None, question


@pytest.mark.parametrize("seed", SEEDS)
def test_one_planted_mistake_is_found_and_nothing_else(seed):
    s = Schedule(seed)
    rows = s.rows()
    at = s.r.randrange(2, len(rows) - 2)
    day = list(s.days.values())[at]
    wrong_day = dt.date.fromordinal(day.toordinal() + 1)
    planted = s.r.choice(
        [
            [rows[at][0], f"31.04.{s.year}", "Monday"],
            [rows[at][0], rows[at][1], f"{wrong_day:%A}"],
        ]
    )
    rows[at] = planted
    (hits,) = s.pieces(rows).values()
    found = [r.name for r, _ in audit(rows_of(hits))[0]]
    assert found == [planted[0]]
    text = s.answer("Which dates in this plan look wrong?", rows)
    assert text is not None
    assert planted[1] in text  # as printed, not corrected
