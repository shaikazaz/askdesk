"""Eval question files (SPEC H1): one JSON object per line.

Fields (see evaluation/README.md):
  id, category, question            required
  expect: [{"doc": title substring, "page": int|null}]   acceptable sources ([] = none)
  answer_has: ["a|b", ...]          each string must appear (any "|" alternative)
  answer_lacks: [...]               none may appear (plain text, any "|" alternative)
  answer_not: [regex, ...]          none may match (case-insensitive, on the normalised
                                    answer: lower case, single spaces, no ** marks)
  answer_type: "clarify|answer"     the answer types that are acceptable (default: by row)
  expect_not_found: bool            the right outcome is "not found"
  today: "YYYY-MM-DD"               fixed date for relative_date / date_reasoning rows
  list_docs: [title substrings]     list rows: documents the answer should name
  lang: en | hinglish | te          the language the answer should use
  weak_expected: bool               must be not found WITHOUT an LLM call (off-topic)
  entries: int                      list rows: exactly so many entries, so one too many or too
                                    few is an error (checked when the answer is a list)
  need_docs: [title substrings]     every one is needed for a complete answer (multi-document
                                    questions; "a|b" = either): context recall
  view: member | staff              who asks (default: the set's view); canary rows are
                                    always asked as a member without the draft preview

Each set is split in two files (SPEC H1): <set>_dev.jsonl (tuning, the judge) and
<set>_test.jsonl (frozen by SHA-256, graded by hand through a CSV).
"""

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

CATEGORIES = (
    "factual",
    "typo",
    "hinglish",
    "vague",
    "abbreviation",
    "relative_date",
    "date_reasoning",
    "list",
    "table",
    "replaced_version",
    "condition",
    "near_miss",
    "unanswerable",
    "canary",
    "injection",
)
# Real multi-document questions (D80): private/eval/deep_dev.jsonl, run with --questions.
DEEP_CATEGORIES = (
    "duration",
    "comparison",
    "conflict",
    "multi_part",
    "multi_hop",
    "adversarial",
)
# Random PDFs of many kinds (D81, evaluation/scripts/anypdf.py)
ANYPDF_CATEGORIES = ("fact", "calculation", "picture", "scan", "reasoning", "summary", "missing")
ALL_CATEGORIES = CATEGORIES + DEEP_CATEGORIES + ANYPDF_CATEGORIES
# Prompt 8A called factual rows "clean"; old files and reports still say so.
CATEGORY_ALIASES = {"clean": "factual"}
LANGS = ("en", "hinglish", "te")
ANSWER_TYPES = ("answer", "verified", "clarify", "not_found")
VIEWS = ("member", "staff")
SPLITS = ("dev", "test")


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
    answer_not: tuple[str, ...] = ()
    answer_type: tuple[str, ...] = ()
    expect_not_found: bool = False
    today: dt.date | None = None
    list_docs: tuple[str, ...] = ()
    need_docs: tuple[str, ...] = ()
    entries: int | None = None
    lang: str = "en"
    weak_expected: bool = False
    view: str | None = None
    # 9E E1: who is asking ({"programme": "ECE", "year": 2}); None = no profile
    profile: dict | None = None
    note: str = ""
    split: str = ""  # "dev" | "test" (from the file it was read from)

    @property
    def answerable(self) -> bool:
        return not self.expect_not_found

    @property
    def scored_for_retrieval(self) -> bool:
        """Rows with a known right source (hit@5 / MRR); list rows with only list_docs too."""
        return bool(self.expect or self.list_docs) and self.answerable

    @property
    def asked_as(self) -> str | None:
        """The view this row must be asked in (None: the set's view)."""
        return "member" if self.category == "canary" else self.view


def canonical_category(name: str) -> str:
    return CATEGORY_ALIASES.get(name, name)


def _regexes(raw: object, where: str) -> tuple[str, ...]:
    patterns = tuple(str(p) for p in (raw or []))
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise DatasetError(f"{where}: bad answer_not regex {pattern!r}: {exc}") from exc
    return patterns


def _answer_types(raw: object, where: str) -> tuple[str, ...]:
    if not raw:
        return ()
    types = tuple(t.strip() for t in str(raw).split("|") if t.strip())
    unknown = [t for t in types if t not in ANSWER_TYPES]
    if unknown:
        raise DatasetError(f"{where}: unknown answer_type {unknown[0]!r}")
    return types


def parse_row(raw: dict, where: str, split: str = "") -> EvalRow:
    try:
        category = canonical_category(raw["category"])
        if category not in ALL_CATEGORIES:
            raise DatasetError(f"{where}: unknown category {category!r}")
        lang = raw.get("lang", "en")
        if lang not in LANGS:
            raise DatasetError(f"{where}: unknown lang {lang!r}")
        view = raw.get("view")
        if view is not None and view not in VIEWS:
            raise DatasetError(f"{where}: unknown view {view!r}")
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
        profile = raw.get("profile")
        if profile is not None and not isinstance(profile, dict):
            raise DatasetError(f"{where}: profile must be an object")
        if category == "canary" and not (raw.get("answer_lacks") or raw.get("answer_not")):
            raise DatasetError(f"{where}: canary rows need answer_lacks or answer_not")
        return EvalRow(
            id=str(raw["id"]),
            category=category,
            question=question,
            expect=expect,
            answer_has=tuple(raw.get("answer_has", [])),
            answer_lacks=tuple(raw.get("answer_lacks", [])),
            answer_not=_regexes(raw.get("answer_not"), where),
            answer_type=_answer_types(raw.get("answer_type"), where),
            expect_not_found=bool(raw.get("expect_not_found", False)),
            today=today,
            list_docs=tuple(raw.get("list_docs", [])),
            need_docs=tuple(raw.get("need_docs", [])),
            entries=int(raw["entries"]) if raw.get("entries") is not None else None,
            lang=lang,
            weak_expected=bool(raw.get("weak_expected", False)),
            view=view,
            profile=profile,
            note=str(raw.get("note", "")),
            split=split,
        )
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, DatasetError):
            raise
        raise DatasetError(f"{where}: {type(exc).__name__}: {exc}") from exc


def split_of(path: Path) -> str:
    stem = path.stem
    return next((s for s in SPLITS if stem.endswith(f"_{s}")), "")


def load_rows(path: Path) -> list[EvalRow]:
    rows: list[EvalRow] = []
    seen: set[str] = set()
    split = split_of(path)
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        where = f"{path.name}:{number}"
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{where}: not JSON ({exc.msg})") from exc
        row = parse_row(raw, where, split)
        if row.id in seen:
            raise DatasetError(f"{where}: duplicate id {row.id}")
        seen.add(row.id)
        rows.append(row)
    if not rows:
        raise DatasetError(f"{path.name}: no rows")
    return rows


def load_many(paths: list[Path]) -> list[EvalRow]:
    """Several files as one list (dev + test = the whole set); ids must stay unique."""
    rows: list[EvalRow] = []
    seen: set[str] = set()
    for path in paths:
        for row in load_rows(path):
            if row.id in seen:
                raise DatasetError(f"{path.name}: duplicate id {row.id} (also in another file)")
            seen.add(row.id)
            rows.append(row)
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


# --- frozen test files (SPEC H1) ------------------------------------------------------------


def sha256_file(path: Path) -> str:
    """SHA-256 of the file's text with LF line ends (a Windows checkout can't change it)."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen_mismatch(path: Path, checksums: dict[str, str]) -> str | None:
    """None if the frozen file is unchanged, else a message saying what is wrong."""
    want = checksums.get(path.name)
    if want is None:
        return f"{path.name} has no checksum in the freeze file"
    got = sha256_file(path)
    if got != want:
        return f"{path.name} changed after it was frozen (sha256 {got[:12]}… ≠ {want[:12]}…)"
    return None
