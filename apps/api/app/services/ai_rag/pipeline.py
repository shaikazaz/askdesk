"""Plan, search, read, write, check: one question through the AI engine (DECISIONS D90).

    question -> AI planner (what is asked, what to search)
             -> semantic search with the planner's texts          \\  again while the analyst
             -> AI evidence analyst (facts with exact quotes)     /   asks for more, at most
                -> code: quote in the source? do the sums               AI_MAX_ROUNDS times
             -> AI writer (blocks, each with the ids of its evidence)
                -> code: every number in its own evidence
             -> AI verifier (does this evidence prove this claim?)
                -> code: the citation and number check of every answer (grounding.py)

Any step that can't be done raises AIFailed and the classic way answers: a claim that was not
checked is never shown. The AI never sees more than the permission filter allows, never does
arithmetic, and never decides about limits."""

import datetime as dt
import json
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.logging import get_logger
from app.models import Document
from app.providers.base import Embedder
from app.providers.chain import DataScope, LLMChain
from app.services.ai_rag.calls import AIFailed, Budget, ask_json
from app.services.ai_rag.integrity import (
    Fact,
    Result,
    block_problem,
    calculate,
    markers,
    proved_fact,
)
from app.services.ai_rag.schemas import (
    Block,
    Conflict,
    Draft,
    Evidence,
    Plan,
    SubQuestion,
    Verdicts,
    short_schema,
)
from app.services.ai_rag.search import (
    listed_documents,
    new_pieces,
    search_texts,
    whole_document,
)
from app.services.context import Source, build_context
from app.services.date_audit import audit
from app.services.grounding import day_months, ground_answer, numbers_in
from app.services.permissions import Viewer
from app.services.plan import total_row
from app.services.prompts import format_today, load_prompt
from app.services.reading import _pieces
from app.services.rows import rows_of
from app.services.search import SearchHit

log = get_logger("app.services.ai_rag")

PROMPT_VERSION = "ai-v1"  # plan-v1 + evidence-v1 + compose-v1 + verify-v1
MAX_SUBQUESTIONS = 6
CHECKED_DOCUMENTS = 2  # read completely when the user asks for wrong dates
MAX_FINDINGS = 25


@dataclass
class AIAnswer:
    text: str  # "" when nothing could be shown
    sources: dict[int, Source]
    reason: str = ""  # why there is no text: not_found | check_removed
    clarify: str = ""
    missing: list[str] = field(default_factory=list)
    conflict: bool = False
    left_out: bool = False  # a claim was removed, so a part of the answer may be gone
    hits: list[SearchHit] = field(default_factory=list)  # everything read, best first
    checks: dict = field(default_factory=dict)
    trace: dict = field(default_factory=dict)


@dataclass
class Asking:
    """What every step needs."""

    session: AsyncSession
    viewer: Viewer
    settings: Settings
    chain: LLMChain
    scope: DataScope
    embedder: Embedder
    today: dt.date
    allow: Callable[[], Awaitable[bool]]
    preview: bool = False
    notes: Sequence[str] = ()  # who is asking
    budget: Budget = field(init=False)

    def __post_init__(self) -> None:
        s = self.settings
        self.budget = Budget(max_calls=s.AI_MAX_CALLS, max_seconds=s.AI_MAX_SECONDS)

    async def ask(self, step: str, schema, **values: str):
        s = self.settings
        messages = load_prompt(f"{step}-v1").messages(
            schema=json.dumps(short_schema(schema), separators=(",", ":")), **values
        )
        return await ask_json(
            step,
            messages,
            schema,
            chain=self.chain,
            scope=self.scope,
            budget=self.budget,
            allow=self.allow,
            max_tokens=s.AI_MAX_TOKENS,
            reasoning_effort=s.LLM_REASONING_EFFORT,
        )


# --- 1. the plan -------------------------------------------------------------------------------


def _document_list(documents: Sequence[Document]) -> str:
    lines = [
        f"{i}. {d.title} ({d.doc_date.isoformat() if d.doc_date else 'no date'})"
        for i, d in enumerate(documents, start=1)
    ]
    return "\n".join(lines) or "none"


async def make_plan(q: Asking, question: str, documents: Sequence[Document]) -> Plan:
    try:
        plan: Plan = await q.ask(
            "plan",
            Plan,
            today=format_today(q.today),
            documents=_document_list(documents),
            question="\n".join([question, *q.notes]),
        )
    except AIFailed as exc:
        if exc.reason != "bad_reply_plan":
            raise
        # no usable plan: the question itself is the search, nothing is guessed
        return Plan(subquestions=[SubQuestion(question=question, queries=[question])])
    subs = [x for x in plan.subquestions if x.question.strip()][:MAX_SUBQUESTIONS]
    plan.subquestions = subs or [SubQuestion(question=question, queries=[question])]
    return plan


def _plan_text(plan: Plan) -> str:
    lines = [f"Intent: {plan.intent}"] if plan.intent else []
    for i, x in enumerate(plan.subquestions, start=1):
        wanted = f" (needs: {', '.join(x.attributes)})" if x.attributes else ""
        lines.append(f"{i}. {x.question}{wanted}")
    lines.append(f"Scope: {plan.scope}")
    lines.append(f"Presentation: {plan.presentation.format}. {plan.presentation.wishes}".strip())
    if plan.uncertain:
        lines.append("Unclear: " + "; ".join(plan.uncertain))
    return "\n".join(lines)


# --- 2 and 3. search and evidence, in rounds ------------------------------------------------------


@dataclass
class Found:
    sources: dict[int, Source] = field(default_factory=dict)
    facts: dict[str, Fact] = field(default_factory=dict)
    results: dict[str, Result] = field(default_factory=dict)
    conflicts: list[Conflict] = field(default_factory=list)
    missing: list[tuple[int, str]] = field(default_factory=list)
    hits: list[SearchHit] = field(default_factory=list)
    rounds: list[dict] = field(default_factory=list)
    complete: bool = False  # what the analyst said after its last search
    refused: int = 0  # facts and calculations of the AI that did not pass the code checks

    @property
    def read(self) -> set[uuid.UUID]:
        return {h.chunk.id for h in self.hits}

    def add_sources(self, hits: Sequence[SearchHit]) -> list[Source]:
        """New sources get the next numbers, so a number means one thing in every round."""
        first = max(self.sources, default=0)
        made = build_context(hits, budget=10**6, keep_all=True).sources
        new = [
            Source(
                **{k: getattr(s, k) for k in s.__dataclass_fields__ if k not in ("n", "label")},
                n=s.n + first,
                label=s.label.replace(f"[S{s.n}]", f"[S{s.n + first}]", 1),
            )
            for s in made
        ]
        self.sources |= {s.n: s for s in new}
        self.hits += hits
        return new

    def add_evidence(self, evidence: Evidence) -> int:
        """Keeps what is proved, under ids of our own. Returns how many facts are new."""
        name = {}
        known = {(f.source, f.record, f.statement) for f in self.facts.values()}
        before = len(self.facts)
        for one in evidence.facts:
            fact = proved_fact(one, f"F{len(self.facts) + 1}", self.sources)
            if fact is None:
                self.refused += 1
                continue
            if (fact.source, fact.record, fact.statement) in known:
                continue
            self.facts[fact.id] = fact
            name[one.id] = fact.id
        for one in evidence.calculations:
            for item in one.inputs:
                item.fact = name.get(item.fact, item.fact)
            done = calculate(one, f"C{len(self.results) + 1}", self.facts, self.results)
            if done is None:
                self.refused += 1
                continue
            self.results[done.id] = done
            name[one.id] = done.id
        self._add_wrong_totals()
        for one in evidence.conflicts:
            one.facts = [i for i in (name.get(x, x) for x in one.facts) if i in self.facts]
            if len(one.facts) > 1:
                self.conflicts.append(one)
        self.missing = [(m.subquestion, m.what.strip()) for m in evidence.missing if m.what.strip()]
        return len(self.facts) - before

    def _add_wrong_totals(self) -> None:
        """A quoted table row whose own parts do not add up to its printed total: arithmetic, so
        code says it, whatever was asked. gpt-oss-120b called 91 "the sum" of 86."""
        told = {r.text for r in self.results.values()}
        for f in list(self.facts.values()):
            source = self.sources[f.source]
            document = SimpleNamespace(id=source.document_id, title=source.title, doc_date=None)
            chunk = SimpleNamespace(
                id=source.chunk_id, content=f.proof, page=source.page, section=source.section
            )
            for t in map(total_row, rows_of([SearchHit(chunk, document, 0.0, None, None, None)])):
                if t is None:
                    continue
                added = " + ".join(str(v) for _, v in t.parts)
                same = "the same as" if t.added == t.total else "NOT the same as"
                text = f"{added} = {t.added}, {same} the printed total {t.total}"
                if text not in told:
                    told.add(text)
                    name = f"C{len(self.results) + 1}"
                    where = f.title or source.section or source.title
                    self.results[name] = Result(
                        name, f.subquestion, f"Sum of the parts, {where}", text, t.added,
                        (f.source,),
                    )  # fmt: skip

    def known_text(self) -> str:
        lines = [f"{f.id}: {f.statement} [S{f.source}]" for f in self.facts.values()]
        lines += [f"{r.id}: {r.proof}" for r in self.results.values()]
        return "\n".join(lines) or "none"


async def gather_evidence(
    q: Asking, question: str, plan: Plan, documents: Sequence[Document]
) -> Found:
    found = Found()
    s = q.settings
    groups: list[list[str]] = [[*x.queries[:3], x.question] for x in plan.subquestions]
    picked = [documents[n - 1] for n in dict.fromkeys(plan.documents) if 1 <= n <= len(documents)]
    for round_ in range(1, s.AI_MAX_ROUNDS + 1):
        hits = await search_texts(
            q.session,
            q.viewer,
            groups,
            documents=picked if round_ == 1 else (),
            settings=s,
            embedder=q.embedder,
            preview=q.preview,
        )
        if round_ == 1 and plan.scope == "whole_document" and hits:
            fresh = await whole_document(
                q.session, q.viewer, hits[0], s.AI_EVIDENCE_TOKENS, q.preview
            )
        else:
            fresh = new_pieces(hits, found.read, s.AI_EVIDENCE_TOKENS)
        if not fresh:
            break
        sources = found.add_sources(fresh)
        evidence: Evidence = await q.ask(
            "evidence",
            Evidence,
            today=format_today(q.today),
            question=question,
            plan=_plan_text(plan),
            known=found.known_text(),
            sources="\n\n".join(f"{x.label}\n{x.content}" for x in sources),
        )
        new = found.add_evidence(evidence)
        found.complete = evidence.complete and not found.missing
        found.rounds.append(
            {
                "round": round_,
                "queries": [t for g in groups for t in g],
                "sources": [{"n": x.n, "title": x.title, "page": x.page} for x in sources],
                "new_facts": new,
                "missing": [w for _, w in found.missing],
                "complete": evidence.complete,
            }
        )
        follow = [t for t in evidence.follow_up_queries if t.strip()][:4]
        # two calls are kept for the writer and the verifier
        if evidence.complete or not q.budget.room_for(3):
            break
        if follow:
            groups = [[t] for t in follow]
        elif found.facts or round_ > 1:
            break
        # nothing found and no idea for another search: once the next best pieces, before "no"
    return found


async def _check_dates(q: Asking, found: Found) -> None:
    """The user asks for wrong dates: calendar arithmetic, so code reads the documents. The AI
    decided that this is the question and which documents it is about."""
    documents = list(dict.fromkeys(h.document.id for h in found.hits))[:CHECKED_DOCUMENTS]
    for document_id in documents:
        hit = next(h for h in found.hits if h.document.id == document_id)
        pieces = await _pieces(q.session, q.viewer, document_id, q.preview)
        rows = rows_of([SearchHit(c, hit.document, 0.0, None, None, None) for c in pieces])
        wrong = [(r, why) for r, why in audit(rows)[0]]
        wrong += [
            (t.row, f"the parts add up to {t.added}, but the printed total is {t.total}")
            for t in map(total_row, rows)
            if t and t.added != t.total
        ]
        number = {x.chunk_id: n for n, x in found.sources.items()}
        for row, why in wrong[:MAX_FINDINGS]:
            if row.hit.chunk.id not in number:
                (new,) = found.add_sources([row.hit])
                number[row.hit.chunk.id] = new.n
            name = f"C{len(found.results) + 1}"
            found.results[name] = Result(
                name,
                1,
                " - ".join(x for x in (row.under, row.name or row.text) if x),
                why,
                None,
                (number[row.hit.chunk.id],),
            )


# --- 4 and 5. write and check ---------------------------------------------------------------------


def _evidence_text(found: Found) -> str:
    lines = []
    for f in found.facts.values():
        s = found.sources[f.source]
        place = f"{s.title}, {s.doc_date or 'no date'}, page {s.page or '?'}"
        above = f" | under: {f.title}" if f.title else ""
        lines.append(f"{f.id} (part {f.subquestion}): {f.statement}\n   text: {f.record}{above}")
        lines.append(f"   from: {place}")
    lines += [
        f"{r.id} (part {r.subquestion}, worked out by code): {r.proof}"
        for r in found.results.values()
    ]
    lines += [f"Conflict between {', '.join(c.facts)}: {c.explanation}" for c in found.conflicts]
    return "\n".join(lines)


def _claims_text(blocks: Sequence[Block], found: Found) -> str:
    out = []
    for n, block in enumerate(blocks, start=1):
        out.append(f"Claim {n}: {block.text}")
        for i in block.evidence:
            if (fact := found.facts.get(i)) is not None:
                s = found.sources[fact.source]
                out.append(f"  - document: {s.title} ({s.doc_date or 'no date'}), page {s.page}")
                if fact.title or s.section:
                    out.append(f"    title above the text: {fact.title or s.section}")
                out.append(f"    text: {fact.record}")
            elif (result := found.results.get(i)) is not None:
                titles = "; ".join(dict.fromkeys(found.sources[n].title for n in result.sources))
                out.append(f"  - worked out by code from {titles}: {result.proof}")
    return "\n".join(out)


def _with_headings(blocks: Sequence[Block], kept: set[int]) -> list[Block]:
    """The kept blocks, and each heading that still has something under it."""
    out: list[Block] = []
    waiting: Block | None = None
    for at, block in enumerate(blocks):
        if block.kind == "heading":
            waiting = block
        elif at in kept:
            out += [waiting, block] if waiting else [block]
            waiting = None
    return out


def _render(blocks: Sequence[Block], found: Found) -> str:
    lines: list[str] = []
    last = ""
    for block in blocks:
        text = " ".join(block.text.replace("[S", "(S").replace(" | ", ", ").split())
        if block.kind == "heading":
            line = f"**{text.strip('*# :')}**"
        else:
            line = f"{text} {markers(block, found.facts, found.results)}"
            line = f"- {line.lstrip('-* ')}" if block.kind == "bullet" else line
        if lines and not (block.kind == last == "bullet"):
            lines.append("")
        lines.append(line)
        last = block.kind
    return "\n".join(lines)


def _heading_ok(block: Block) -> bool:
    """A heading has no evidence, so it may carry no fact: no date, no long sentence."""
    return len(block.text.split()) <= 12 and not day_months(block.text)


async def write_and_check(
    q: Asking, question: str, plan: Plan, found: Found
) -> tuple[str, list[dict]]:
    """(the checked answer, what was removed and why)."""
    draft: Draft = await q.ask(
        "compose",
        Draft,
        today=format_today(q.today),
        question=question,
        plan=_plan_text(plan),
        evidence=_evidence_text(found),
        missing="; ".join(w for _, w in found.missing) or "nothing",
    )
    removed: list[dict] = []
    blocks = [b for b in draft.blocks if b.text.strip() and (b.kind != "heading" or _heading_ok(b))]
    passed = []
    for at, block in enumerate(blocks):
        if block.kind == "heading":
            continue
        if problem := block_problem(block, found.facts, found.results, found.sources):
            removed.append({"text": block.text, "reason": problem})
        else:
            passed.append(at)
    if not passed:
        return "", removed
    claims = [blocks[at] for at in passed]
    verdicts: Verdicts = await q.ask(
        "verify", Verdicts, question=question, claims=_claims_text(claims, found)
    )
    said = {}
    for v in verdicts.verdicts:  # two verdicts for one claim: the strict one counts
        said[v.claim] = said.get(v.claim, True) and v.verdict == "supported"
    kept = set()
    for n, at in enumerate(passed, start=1):
        if said.get(n):
            kept.add(at)
        else:  # no verdict is no proof
            reason = next((v.reason for v in verdicts.verdicts if v.claim == n), "no verdict")
            removed.append({"text": blocks[at].text, "reason": "not_proved", "why": reason})
    if not kept:
        return "", removed
    text = _render(_with_headings(blocks, kept), found)
    worked_out = " ".join(r.proof for r in found.results.values())
    grounded = ground_answer(  # the same last check as every other answer
        text,
        found.sources,
        trusted_numbers=numbers_in(worked_out),
        trusted_dates=day_months(worked_out),
        question=question,
        grids_only=True,
    )
    removed += [{"text": d["text"], "reason": d["reason"]} for d in grounded.dropped]
    return (grounded.text if grounded.kept else ""), removed


# --- all of it ------------------------------------------------------------------------------------


def _open_parts(plan: Plan, found: Found) -> list[str]:
    """What the user is told is missing: what the analyst named, and each part with no fact.
    The part numbers come from the AI: when it says that nothing is missing, or puts every fact
    under one number, they prove no gap (seen with gpt-oss-20b on a complete answer)."""
    parts = [what for _, what in found.missing]
    named = {n for n, _ in found.missing}
    have = {f.subquestion for f in found.facts.values()}
    have |= {r.subquestion for r in found.results.values()}
    unsure = found.complete or (len(have) == 1 and len(found.facts) > 1)
    for n, x in enumerate([] if unsure else plan.subquestions, start=1):
        if n not in have and n not in named:
            parts.append(x.question.strip(" ?."))
    return list(dict.fromkeys(parts))[:MAX_SUBQUESTIONS]


async def answer(q: Asking, question: str) -> AIAnswer:
    documents = await listed_documents(q.session, q.viewer, q.preview)
    plan = await make_plan(q, question, documents)
    out = AIAnswer("", {}, trace={"plan": plan.model_dump()})
    if plan.clarify.strip() and not any(x.queries for x in plan.subquestions):
        out.clarify = plan.clarify.strip()
    else:
        found = await gather_evidence(q, question, plan, documents)
        if plan.check_printed_dates:
            await _check_dates(q, found)
        removed: list[dict] = []
        if found.facts or found.results:
            out.text, removed = await write_and_check(q, question, plan, found)
            out.reason = "" if out.text else "check_removed"
        else:
            out.reason = "model_not_found"
        out.sources, out.hits = found.sources, found.hits
        out.missing = _open_parts(plan, found)
        out.conflict = bool(found.conflicts)
        out.left_out = bool(out.text and removed)
        out.trace |= {
            "rounds": found.rounds,
            "facts": [
                {"id": f.id, "part": f.subquestion, "statement": f.statement,
                 "source": f.source, "quote": f.record, "under": f.title}
                for f in found.facts.values()
            ],
            "calculations": [{"id": r.id, "text": r.proof} for r in found.results.values()],
            "conflicts": [c.explanation for c in found.conflicts],
            "removed": removed,
        }  # fmt: skip
        out.checks = {"refused_facts": found.refused, "removed_claims": len(removed),
                      "searches": len(found.rounds)}  # fmt: skip
    out.checks |= {"engine": "ai", "llm_calls": q.budget.calls}
    out.trace["calls"] = q.budget.log
    log.info("ai_rag_done", calls=q.budget.calls, reason=out.reason or "answer")
    return out
