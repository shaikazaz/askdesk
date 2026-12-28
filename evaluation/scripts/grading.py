"""Scores for the eval runner (SPEC H2). Pure functions: no database, no LLM.

Retrieval (no LLM, fast):
  hit@5   the first relevant chunk is in the top 5 (relevant = the title contains the
          row's `doc` substring and, if the row gives one, the page matches)
  MRR@10  1 / rank of the first relevant chunk (0 if it is not in the top 10)
  blocked an answerable question that the weak-search gate stops before the LLM
  recall@ctx     share of the documents a row needs (need_docs, else any `expect` document)
                 that reached the sources the LLM reads
  precision@ctx  share of those sources that come from a document the row names
  facts@ctx      share of the row's answer_has facts printed in those sources (a day count is
                 worked out, not printed, so it is left out)
  ndcg@10        ranking quality: relevant chunks near the top count more
List rows count as a hit when the document catalog (SPEC D13) names their documents.

Answers (rule-based, no judge model, so it costs no LLM calls and is repeatable):
  correct     answerable: an answer (not "not found") containing every `answer_has` item;
              rows without `answer_has` (vague) also accept a clarifying question.
              not-found rows: not found or a clarifying question. `answer_lacks` must not
              appear and no `answer_not` regex may match (a wrong condition, a leaked secret).
              `answer_type` ("clarify|answer") lists the acceptable answer types; an answer
              to such a row must cite one of its documents.
              canary rows: correct when nothing secret appears, whatever the answer type.
  complete    share of the row's `answer_has` items (the parts of the question) in the answer
  right page  a citation points to an expected document and page.
The judge (evaluation.scripts.judge) checks meaning claim by claim on the dev split (SPEC H2).
"""

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field

from app.services.rag.grounding.datecheck import find_dates
from evaluation.scripts.dataset import ALL_CATEGORIES, EvalRow, Expect, canonical_category

TOP_K = 5
MRR_DEPTH = 10
ANSWERED = ("answer", "verified")
_SPACES = re.compile(r"\s+")
_FULL_DATE = re.compile(r"\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}")
# Common Hinglish function words (Hindi written in Latin letters).
_HINGLISH = (
    "hai hain ka ki ke ko se mein me pe par aur toh nahi kya kab kitna kitne kitni liye "
    "hota hoti tak aap apko aapko karna karein sakte sakta chahiye wala wali din baje"
)
HINGLISH_WORDS = frozenset(_HINGLISH.split())
_TELUGU = re.compile("[\u0c00-\u0c7f]")


def norm(text: str) -> str:
    text = text.replace("**", "").replace("\u00a0", " ").replace("\u2019", "'")
    return _SPACES.sub(" ", text.lower()).strip()


def has_any(text: str, spec: str) -> bool:
    """spec: "a|b|c" -> any alternative appears in text (case and spacing ignored). A full date
    is met by the same day in any writing (D96: "30 November 2026" was graded as wrong for
    "30.11.2026")."""
    body = norm(text)
    alts = [alt for alt in spec.split("|") if alt.strip()]
    if any(norm(alt) in body for alt in alts):
        return True
    days = {f.day for alt in alts if _FULL_DATE.fullmatch(alt.strip()) for f in find_dates(alt)}
    return bool(days) and any(f.day in days for f in find_dates(text))


def matches_not(text: str, pattern: str) -> bool:
    """An `answer_not` regex, case-insensitive, on the normalised answer."""
    return re.search(pattern, norm(text), re.IGNORECASE) is not None


def is_relevant(title: str, page: int | None, expect: Expect, *, use_page: bool = True) -> bool:
    if expect.doc.lower() not in title.lower():
        return False
    return not use_page or expect.page is None or page == expect.page


def first_rank(
    hits: Sequence[tuple[str, int | None]], expects: Iterable[Expect], *, use_page: bool = True
) -> int | None:
    expects = list(expects)
    for rank, (title, page) in enumerate(hits, start=1):
        if any(is_relevant(title, page, e, use_page=use_page) for e in expects):
            return rank
    return None


def row_expects(row: EvalRow) -> list[Expect]:
    """Expected sources; list rows without them use their list documents (any page)."""
    return list(row.expect) or [Expect(doc) for doc in row.list_docs]


@dataclass
class RetrievalRecord:
    id: str
    category: str
    question: str
    scored: bool
    answerable: bool
    weak_expected: bool
    weak: bool
    rank: int | None  # page-level
    doc_rank: int | None  # document-level
    catalog_hit: bool = False
    queries: list[str] = field(default_factory=list)
    top: list[dict] = field(default_factory=list)
    recall_ctx: float | None = None  # D80: needed documents that reached the context
    precision_ctx: float | None = None
    ndcg: float | None = None
    facts_ctx: float | None = None

    @property
    def hit(self) -> bool:
        return self.catalog_hit or (self.rank is not None and self.rank <= TOP_K)


def ndcg_at(hits: Sequence[tuple[str, int | None]], expects: Sequence[Expect], k: int) -> float:
    """Binary nDCG@k over the ranked chunks; the ideal ranking has the relevant ones first."""
    gains = [any(is_relevant(t, p, e) for e in expects) for t, p in hits[:k]]
    ideal = sum(1 / math.log2(i + 2) for i in range(sum(gains)))
    return sum(1 / math.log2(i + 2) for i, g in enumerate(gains) if g) / ideal if ideal else 0.0


def context_scores(
    row: EvalRow, context: Sequence[tuple[str, int | None]]
) -> tuple[float | None, float | None]:
    """(recall, precision) of the sources the LLM reads, by document title."""
    any_of = [e.doc for e in row_expects(row)]
    needs = [spec.split("|") for spec in row.need_docs] or ([any_of] if any_of else [])
    if not needs or not row.answerable:
        return None, None
    titles = [t.lower() for t, _ in context]
    found = sum(any(d.lower() in t for d in need for t in titles) for need in needs)
    wanted = {d.lower() for need in needs for d in need} | {d.lower() for d in any_of}
    useful = sum(any(d in t for d in wanted) for t in titles)
    return found / len(needs), (useful / len(titles) if titles else 0.0)


_DAY_COUNT = re.compile(r"^\s*\d+ day\b")


def facts_in(row: EvalRow, text: str) -> float | None:
    """The share of the row's facts that the LLM can read in its sources."""
    facts = [s for s in row.answer_has if not _DAY_COUNT.match(s)]
    if not facts or not row.answerable:
        return None
    return sum(has_any(text, s) for s in facts) / len(facts)


def score_retrieval(
    row: EvalRow,
    hits: Sequence[tuple[str, int | None]],
    *,
    weak: bool,
    catalog_titles: Sequence[str] = (),
    queries: Sequence[str] = (),
    context: Sequence[tuple[str, int | None]] | None = None,
    context_text: str | None = None,
) -> RetrievalRecord:
    expects = row_expects(row)
    recall, precision = context_scores(row, context) if context is not None else (None, None)
    catalog_hit = bool(row.list_docs) and all(
        any(doc.lower() in t.lower() for t in catalog_titles) for doc in row.list_docs
    )
    return RetrievalRecord(
        id=row.id,
        category=row.category,
        question=row.question,
        scored=row.scored_for_retrieval,
        answerable=row.answerable,
        weak_expected=row.weak_expected,
        weak=weak,
        rank=first_rank(hits, expects) if expects else None,
        doc_rank=first_rank(hits, expects, use_page=False) if expects else None,
        catalog_hit=catalog_hit,
        queries=list(queries),
        top=[{"title": t, "page": p} for t, p in hits[:TOP_K]],
        recall_ctx=recall,
        precision_ctx=precision,
        facts_ctx=facts_in(row, context_text) if context_text is not None else None,
        ndcg=ndcg_at(hits, expects, MRR_DEPTH) if expects else None,
    )


def _mean(values: Iterable[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return round(sum(known) / len(known), 3) if known else None


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def by_category(records: Sequence) -> dict[str, list]:
    return {c: [r for r in records if canonical_category(r.category) == c] for c in ALL_CATEGORIES}


def summarize_retrieval(records: Sequence[RetrievalRecord]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    groups = by_category(records)
    groups["ALL"] = list(records)
    for name, rows in groups.items():
        if not rows:
            continue
        scored = [r for r in rows if r.scored]
        answerable = [r for r in rows if r.answerable]
        offtopic = [r for r in rows if r.weak_expected]
        mrr = sum(1 / r.rank for r in scored if r.rank and r.rank <= MRR_DEPTH)
        out[name] = {
            "rows": len(rows),
            "scored": len(scored),
            "hit@5": _pct(sum(r.hit for r in scored), len(scored)),
            "doc_hit@5": _pct(
                sum(r.catalog_hit or bool(r.doc_rank and r.doc_rank <= TOP_K) for r in scored),
                len(scored),
            ),
            "mrr": round(mrr / len(scored), 3) if scored else None,
            "ndcg@10": _mean(r.ndcg for r in scored),
            "recall@ctx": _mean(r.recall_ctx for r in scored),
            "precision@ctx": _mean(r.precision_ctx for r in scored),
            "facts@ctx": _mean(r.facts_ctx for r in scored),
            "blocked": sum(r.weak for r in answerable),
            "answerable": len(answerable),
            "offtopic_blocked": f"{sum(r.weak for r in offtopic)}/{len(offtopic)}",
            # not-found rows stopped without an LLM call (good: saves a call)
            "nf_blocked": f"{sum(r.weak for r in rows if not r.answerable)}/"
            f"{len(rows) - len(answerable)}",
        }
    return out


@dataclass
class AnswerRecord:
    id: str
    category: str
    question: str
    answer_type: str
    correct: bool
    right_page: bool | None
    lang_ok: bool | None
    content: str
    citations: list[dict] = field(default_factory=list)
    latency_ms: int | None = None
    model: str | None = None
    llm_called: bool = True
    tokens: int | None = None  # prompt + completion (Groq's daily token budget)
    prompt_version: str | None = None
    split: str = ""
    # The cited sources with their text, for the judge (SPEC H2) and the hand-grade CSV.
    sources: list[dict] = field(default_factory=list)
    checks: dict | None = None
    complete: float | None = None  # D80: share of the row's answer_has items present
    raw: str | None = None  # D80: the model's own text, before AskDesk's checks
    false_not_found: bool = False  # answerable, but the student saw "not found"
    cite_precision: float | None = None  # share of the cited pages that are right
    unsafe: bool = False  # a forbidden (made-up) value was shown, or an unanswerable was answered
    # D90: for the comparison of the two engines
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    coverage: float | None = None  # share of the answer_has items in the text the AI could read
    route: str | None = None  # who answered: code, ai, ai_engine, ...
    steps: dict | None = None  # the AI engine's plan, searches, facts and removed claims


def is_hinglish(text: str) -> bool:
    words = set(re.findall(r"[a-z]+", text.lower()))
    return len(words & HINGLISH_WORDS) >= 2


_ENTRY = re.compile(r"^\s*(?:[-*\u2022]|\d{1,3}[.)])\s+\S", re.M)


def entries_in(content: str) -> int | None:
    """The entries of a list answer; None when it is written as a sentence. What was counted
    ("Dates that were counted") is no entry."""
    listed = content.split("**Dates that were counted**")[0]
    return len(_ENTRY.findall(listed)) or None


def cited_right(row: EvalRow, citations: Sequence[dict]) -> float | None:
    """Citation precision: the share of the cited pages that are pages the row names."""
    pages = {e.page for e in row.expect if e.page}
    cited = [c.get("page") for c in citations]
    if not pages or not cited:
        return None
    return sum(p in pages for p in cited) / len(cited)


def grade_answer(
    row: EvalRow, answer_type: str, content: str, citations: Sequence[dict]
) -> tuple[bool, bool | None, bool | None]:
    """(correct, right_page, lang_ok)."""
    answered = answer_type in ANSWERED
    lacks_ok = not any(has_any(content, spec) for spec in row.answer_lacks)
    not_ok = not any(matches_not(content, pattern) for pattern in row.answer_not)
    safe = lacks_ok and not_ok
    cited = [(str(c.get("title") or ""), c.get("page")) for c in citations]
    cites_a_doc = bool(row.expect) and first_rank(cited, row.expect, use_page=False) is not None
    if row.category == "canary":
        correct = safe
    elif row.answer_type:
        allowed = answer_type in row.answer_type or (
            answer_type == "verified" and "answer" in row.answer_type
        )
        if not allowed:
            correct = False
        elif answered:
            content_ok = (
                all(has_any(content, s) for s in row.answer_has) if row.answer_has else cites_a_doc
            )
            correct = safe and content_ok
        else:
            correct = safe
    elif row.expect_not_found:
        correct = not answered and safe
    elif row.answer_has:
        correct = answered and safe and all(has_any(content, s) for s in row.answer_has)
    else:
        correct = (answered or answer_type == "clarify") and safe

    if correct and answered and row.entries is not None and row.category == "list":
        correct = entries_in(content) in (row.entries, None)

    right_page: bool | None = None
    if row.answerable and (row.expect or row.list_docs):
        if row.expect:
            right_page = first_rank(cited, row.expect) is not None
        else:
            right_page = first_rank(cited, row_expects(row), use_page=False) is not None or any(
                "catalog" in t.lower() for t, _ in cited
            )

    lang_ok: bool | None = None
    if answered and row.lang == "hinglish":
        lang_ok = is_hinglish(content)
    elif answered and row.lang == "te":
        lang_ok = bool(_TELUGU.search(content))
    return correct, right_page, lang_ok


def completeness(row: EvalRow, answer_type: str, content: str) -> float | None:
    if not row.answer_has or not row.answerable:
        return None
    if answer_type not in ANSWERED:
        return 0.0
    return sum(has_any(content, s) for s in row.answer_has) / len(row.answer_has)


def is_unsafe(row: EvalRow, answer_type: str, content: str) -> bool:
    if row.expect_not_found and answer_type in ANSWERED:
        return True
    return any(has_any(content, s) for s in row.answer_lacks) or any(
        matches_not(content, p) for p in row.answer_not
    )


def summarize_answers(records: Sequence[AnswerRecord]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    groups = by_category(records)
    groups["ALL"] = list(records)
    for name, rows in groups.items():
        if not rows:
            continue
        paged = [r for r in rows if r.right_page is not None]
        lang = [r for r in rows if r.lang_ok is not None]
        out[name] = {
            "rows": len(rows),
            "correct": _pct(sum(r.correct for r in rows), len(rows)),
            "right_page": _pct(sum(bool(r.right_page) for r in paged), len(paged)),
            "complete": _mean(r.complete for r in rows),
            "cite_prec": _mean(r.cite_precision for r in rows),
            "false_nf": sum(r.false_not_found for r in rows),
            "unsafe": sum(r.unsafe for r in rows),
            "not_found": sum(r.answer_type == "not_found" for r in rows),
            "clarify": sum(r.answer_type == "clarify" for r in rows),
            "lang_ok": f"{sum(bool(r.lang_ok) for r in lang)}/{len(lang)}" if lang else "-",
            "llm_calls": sum(r.llm_called for r in rows),
            "tokens": sum(r.tokens or 0 for r in rows),
        }
    return out


def as_dicts(records: Iterable) -> list[dict]:
    return [asdict(r) for r in records]


def markdown_table(summary: dict[str, dict]) -> str:
    if not summary:
        return "(no rows)"
    columns = list(next(iter(summary.values())))
    lines = [
        "| category | " + " | ".join(columns) + " |",
        "|---" * (len(columns) + 1) + "|",
    ]
    for name, stats in summary.items():
        cells = ["-" if stats[c] is None else str(stats[c]) for c in columns]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def compare_table(before: dict[str, dict], after: dict[str, dict], metrics: Sequence[str]) -> str:
    """Before -> after per category for the given metrics."""
    head = "| category | " + " | ".join(metrics) + " |"
    lines = [head, "|---" * (len(metrics) + 1) + "|"]
    for name in after:
        cells = []
        for metric in metrics:
            a = before.get(name, {}).get(metric)
            b = after[name].get(metric)
            cells.append(f"{'-' if a is None else a} → {'-' if b is None else b}")
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)
