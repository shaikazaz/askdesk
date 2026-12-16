"""Eval question files (SPEC H1): one JSON object per line.

Fields (see evals/README.md):
  id, category, question            required
  expect: [{"doc": title substring, "page": int|null}]   acceptable sources ([] = none)
  answer_has: ["a|b", ...]          each string must appear (any "|" alternative)
  answer_lacks: [...]               none may appear
  expect_not_found: bool            the right outcome is "not found"
  today: "YYYY-MM-DD"               fixed date for relative_date rows
  list_docs: [title substrings]     list rows: documents the answer should name
  lang: en | hinglish | te          the language the answer should use
  weak_expected: bool               must be not found WITHOUT an LLM call (off-topic)
"""

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path

CATEGORIES = (
    "clean",
    "typo",
    "hinglish",
    "vague",
    "abbreviation",
    "relative_date",
    "list",
    "table",
    "replaced_version",
    "near_miss",
    "unanswerable",
    "injection",
)
LANGS = ("en", "hinglish", "te")


class DatasetError(ValueError):
    pass


@dataclass(frozen=True)
class Expect:
    doc: str
    page: int | None = None


@dataclass(frozen=True)
class EvalRow:
    id: str
    category: str
    question: str
    expect: tuple[Expect, ...] = ()
    answer_has: tuple[str, ...] = ()
    answer_lacks: tuple[str, ...] = ()
    expect_not_found: bool = False
    today: dt.date | None = None
    list_docs: tuple[str, ...] = ()
    lang: str = "en"
    weak_expected: bool = False
    note: str = ""

    @property
    def answerable(self) -> bool:
        return not self.expect_not_found

    @property
    def scored_for_retrieval(self) -> bool:
        """Rows with a known right source (hit@5 / MRR); list rows with only list_docs too."""
        return bool(self.expect or self.list_docs) and self.answerable


def parse_row(raw: dict, where: str) -> EvalRow:
    try:
        category = raw["category"]
        if category not in CATEGORIES:
            raise DatasetError(f"{where}: unknown category {category!r}")
        lang = raw.get("lang", "en")
        if lang not in LANGS:
            raise DatasetError(f"{where}: unknown lang {lang!r}")
        question = str(raw["question"]).strip()
        if not question:
            raise DatasetError(f"{where}: empty question")
        expect = tuple(
            Expect(str(e["doc"]), int(e["page"]) if e.get("page") is not None else None)
            for e in raw.get("expect", [])
        )
        today = dt.date.fromisoformat(raw["today"]) if raw.get("today") else None
        if category == "relative_date" and today is None:
            raise DatasetError(f"{where}: relative_date rows need 'today'")
        return EvalRow(
            id=str(raw["id"]),
            category=category,
            question=question,
            expect=expect,
            answer_has=tuple(raw.get("answer_has", [])),
            answer_lacks=tuple(raw.get("answer_lacks", [])),
            expect_not_found=bool(raw.get("expect_not_found", False)),
            today=today,
            list_docs=tuple(raw.get("list_docs", [])),
            lang=lang,
            weak_expected=bool(raw.get("weak_expected", False)),
            note=str(raw.get("note", "")),
        )
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, DatasetError):
            raise
        raise DatasetError(f"{where}: {type(exc).__name__}: {exc}") from exc


def load_rows(path: Path) -> list[EvalRow]:
    rows: list[EvalRow] = []
    seen: set[str] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        where = f"{path.name}:{number}"
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{where}: not JSON ({exc.msg})") from exc
        row = parse_row(raw, where)
        if row.id in seen:
            raise DatasetError(f"{where}: duplicate id {row.id}")
        seen.add(row.id)
        rows.append(row)
    if not rows:
        raise DatasetError(f"{path.name}: no rows")
    return rows


def sample(rows: list[EvalRow], per_category: int | None) -> list[EvalRow]:
    """The first `per_category` rows of each category (file order): the same sample every
    run, so before/after answer scores compare the same questions."""
    if per_category is None:
        return rows
    counts: dict[str, int] = {}
    out = []
    for row in rows:
        if counts.get(row.category, 0) < per_category:
            counts[row.category] = counts.get(row.category, 0) + 1
            out.append(row)
    return out
