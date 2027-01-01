"""Answer one question as a stream of events (SPEC D2-D4, E1-E6, F3; DECISIONS D100).

The pipeline, one step after the other:

 1. fixed replies     the student's own records: no search, no AI
 2. standalone        a follow-up ("and when?") becomes a full question; a question that is
                      complete already skips this AI call
 3. verified answers  a near-identical question that staff approved before
 4. find_evidence     hybrid search through the one permission filter, then what the AI reads
 5. stop early        nothing close enough, or the rules differ by branch: no AI call.
                      Wrong dates in a document and days between two dates: Python answers
 6. stream_draft      ONE AI call: it understands the question and writes the answer
 7. checked_answer    calculations by Python, every sentence checked against its source, and
                      a list compared with the table rows that code chose
 8. finish            save the answer and send "done"

Events (E4): meta, token, citation, done, error. Exactly one of done / error ends a stream.
"""

import asyncio
import datetime as dt
import math
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field

from app.core.logging import get_logger
from app.providers.base import ChatMessage, EmbeddingError, LLMUsage
from app.providers.chain import AllProvidersFailed, DataScope, StreamBroken, StreamStarted
from app.providers.openai_compat import estimate_tokens
from app.services.authentication.permissions import Viewer
from app.services.documents import profiles
from app.services.rag.chunking.chunking import count_tokens
from app.services.rag.citations.citations import (
    LiveText,
    check_citations,
    looks_not_found,
    new_valid_citations,
    with_brackets,
)
from app.services.rag.context.context import Context, Source, add_catalog
from app.services.rag.context.coverage import (
    PARTS_ONLY,
    asks_for_every,
    doubtful_note,
    missed_note,
    unread_note,
    word_to_find,
)
from app.services.rag.context.reading import Reading, read_documents
from app.services.rag.generation.answer_record import (
    CHECK_REMOVED_MESSAGE,
    CUT_MESSAGE,
    INTERNAL_MESSAGE,
    LLM_MESSAGES,
    NOT_FOUND_MESSAGE,
    STREAM_BROKEN_MESSAGE,
    AskContext,
    Event,
    Outcome,
    cap_message,
    elapsed_ms,
    finish,
    message_origin,
    save_disconnected,
    searched_note,
    tried_sources,
    verified_events,
)
from app.services.rag.generation.calculate import fill_in
from app.services.rag.generation.prompts import answer_messages, format_today, today_in_kolkata
from app.services.rag.generation.table_answers import (
    date_problems,
    duration,
    forgotten_duration,
    row_list,
    with_missing_rows,
)
from app.services.rag.grounding.datecheck import date_warnings, with_right_weekdays
from app.services.rag.grounding.freshness import annotate_citations
from app.services.rag.grounding.grounding import (
    Grounded,
    ground_answer,
    missing_parts,
    with_left_out_conditions,
)
from app.services.rag.preprocessing.pii import without_masked
from app.services.rag.query.clarify import clarify_message, closest_documents, is_vague
from app.services.rag.query.language import language_note
from app.services.rag.query.personal_records import classify as classify_personal
from app.services.rag.query.personal_records import close_call as personal_close_call
from app.services.rag.query.personal_records import reply_for as personal_reply
from app.services.rag.query.query_rewrite import rewrite_for_search
from app.services.rag.query.rewrite import rewrite_question, stands_alone
from app.services.rag.retrieval.catalog import CATALOG_TITLE
from app.services.rag.retrieval.retrieve import Retrieval, retrieve
from app.services.rag.retrieval.search import SearchHit

__all__ = ["AskContext", "Event", "Outcome", "Viewer", "answer_events", "message_origin"]

log = get_logger("app.services.rag.generation.answer")

TRIED_WHEN_WEAK = 5  # hits listed for staff when search was too weak to call the AI
BRANCH_CHECK_TOP = 3  # the best sources looked at for "the rules differ by branch"
TRACE_HITS = 20
SUGGESTION_FIELDS = ("document_id", "chunk_id", "title", "doc_date", "page")
_MARKER = re.compile(r"\[S(\d+)\]")


# --- 4. evidence ------------------------------------------------------------------------------


@dataclass
class Found:
    """What the search found and what the AI will read."""

    question: str
    retrieval: Retrieval
    reading: Reading
    context: Context
    asker: profiles.Profile
    today: dt.date

    @property
    def weak(self) -> bool:
        return self.retrieval.weak or not self.context.sources


def _search_rewriter(ctx: AskContext, scope: DataScope):
    """SPEC D6, off by default (QUERY_REWRITE)."""
    if ctx.search_rewriter is not None or ctx.search_rewrite_chain is None:
        return ctx.search_rewriter

    async def rewrite(question: str, notes: list[str]):
        if not await use_llm(ctx):
            return None
        return await rewrite_for_search(ctx.search_rewrite_chain, scope, question, notes=notes)

    return rewrite


async def find_evidence(
    ctx: AskContext, scope: DataScope, question: str, vector: list[float] | None
) -> Found:
    s = ctx.settings
    demo_day = s.DEMO_TODAY if ctx.workspace.is_demo else None
    today = ctx.today or demo_day or today_in_kolkata()
    found = await retrieve(
        ctx.session,
        ctx.viewer,
        without_masked(question) or question,
        settings=s,
        embedder=ctx.embedder,
        vector=vector,
        today=today,
        preview_drafts=ctx.preview_drafts,
        rewriter=_search_rewriter(ctx, scope),
    )
    # the asker's branch and "everyone" first; other branches stay, labelled, at the end
    asker = profiles.with_question(
        ctx.profile, question, profiles.options_of(ctx.workspace.settings)
    )
    ranked = profiles.ranked_by_fit(
        list(found.result.candidates),
        lambda h: profiles.fit(profiles.applies_of(getattr(h.document, "applies_to", None)), asker),
        top_n=s.SEARCH_TOP_N,
    )
    catalog = found.catalog_text
    budget = s.CONTEXT_TOKEN_BUDGET - (count_tokens(catalog) if catalog else 0)
    reading = await read_documents(
        ctx.session,
        ctx.viewer,
        question,
        ranked,
        asked=found.asked,
        settings=s,
        budget=max(budget, s.CONTEXT_TOKEN_BUDGET // 3),
        per_document=found.per_document or s.CONTEXT_MAX_CHUNKS_PER_DOC,
        preview_drafts=ctx.preview_drafts,
        meanings=[meaning for _, meaning in found.glossary],
        named=found.named,
    )
    context = reading.context
    if catalog:  # D13: "which circulars came this month?" also sees the list of documents
        context = add_catalog(context, catalog, today.isoformat(), CATALOG_TITLE)
    chosen = {source.chunk_id for source in reading.best.sources}
    ctx.sources_tried = tried_sources(
        [h for h in ranked if h.chunk.id in chosen] or found.result.hits[:TRIED_WHEN_WEAK]
    )
    if ctx.trace is not None:
        ctx.trace |= retrieval_trace(found, ranked, context, reading.hits)
        ctx.trace |= {"question_used": question, "attempts": []}
    return Found(question, found, reading, context, asker, today)


def retrieval_trace(
    found: Retrieval, ranked: Sequence[SearchHit], context: Context, read: Sequence[SearchHit]
) -> dict:
    """What the search did, for the staff "why this answer?" view (never for students)."""
    used = {s.chunk_id: s.n for s in context.sources if s.chunk_id is not None}
    first = list(ranked[:TRACE_HITS])
    hits = first + [h for h in ranked[TRACE_HITS:] if h.chunk.id in used]
    shown = {h.chunk.id for h in hits}
    hits += [h for h in read if h.chunk.id not in shown]
    return {
        "queries": found.queries,
        "corrections": found.corrections,
        "parts": found.parts,
        "named_documents": found.named,
        "academic_years": sorted(found.years) if found.years else [],
        "weak": found.weak,
        "best_similarity": found.result.best_similarity,
        "context": context.text,
        "hits": [
            tried
            | {
                "rank": i,
                "source": used.get(h.chunk.id),
                "similarity": h.similarity,
                "vector_rank": h.vector_rank,
                "keyword_rank": h.keyword_rank,
                "score": h.score,
                "content": h.chunk.content,
            }
            for i, (h, tried) in enumerate(zip(hits, tried_sources(hits), strict=True), start=1)
        ],
    }


def branch_question(sources: Sequence[Source]) -> str | None:
    """9E E1: "Which branch are you in?" when the best sources are for different branches."""
    groups = [s.applies.programmes for s in sources[:BRANCH_CHECK_TOP] if s.applies.programmes]
    if len({tuple(g) for g in groups}) < 2:
        return None
    names = list(dict.fromkeys(p for g in groups for p in g))
    return (
        "Which branch are you in? The documents give different rules for "
        + ", ".join(names[:-1])
        + f" and {names[-1]}. Ask again with it, "
        f'for example "{names[0]} lab exam dates".'
    )


# --- 6. the one AI call -----------------------------------------------------------------------


@dataclass
class Draft:
    """What the AI wrote."""

    text: str = ""
    provider: str | None = None
    model: str | None = None
    usage: list[LLMUsage] = field(default_factory=list)
    messages: list[ChatMessage] = field(default_factory=list)

    @property
    def cut(self) -> bool:
        return bool(self.usage and self.usage[-1].cut)

    def as_saved(self, prompt_version: str) -> dict:
        """Provider, model and tokens for the message; estimates when none were reported."""
        used = self.usage[-1] if self.usage else LLMUsage(None, None)
        return {
            "provider": self.provider,
            "model": self.model,
            "prompt_version": prompt_version,
            "prompt_tokens": used.prompt_tokens or estimate_tokens(self.messages),
            "completion_tokens": used.completion_tokens or count_tokens(self.text),
        }


def question_notes(r: Retrieval) -> list[str]:
    """What AskDesk knows about the question: its dates, abbreviations and named documents."""
    notes = [f"{n} (resolved from today's date)" for n in r.date_notes]
    notes += [f'"{term}" means "{meaning}" (college glossary)' for term, meaning in r.glossary]
    if r.named:
        notes.append("the question names these documents: " + "; ".join(r.named))
    return notes


async def stream_draft(
    ctx: AskContext, scope: DataScope, found: Found, draft: Draft
) -> AsyncIterator[Event]:
    """Sends the answer to the reader while the AI writes it, and fills in `draft`."""
    s = ctx.settings
    about_the_asker = [language_note(found.question), profiles.profile_note(found.asker)]
    notes = question_notes(found.retrieval) + found.reading.notes
    notes += [n for n in about_the_asker if n]
    draft.messages = answer_messages(
        workspace_name=ctx.workspace.name,
        question=found.question,
        sources_text=found.context.text,
        today=found.today,
        version=s.ANSWER_PROMPT_VERSION,
        notes=notes,
    )
    sources = found.context.by_number()
    skipped: list[dict] = []
    if ctx.trace is not None:
        ctx.trace |= {"notes": notes, "prompt": draft.messages, "providers_skipped": skipped}
    live = LiveText()
    cited: set[int] = set()

    def nothing_shown() -> bool:
        return live.nothing_shown

    def events(shown: str) -> list[Event]:
        out = []
        if shown:
            ctx.first_token_ms = ctx.first_token_ms or elapsed_ms(ctx)
            out.append(Event("token", {"text": shown}))
        if not live.not_found:
            new = new_valid_citations(draft.text, set(sources), cited)
            cited.update(new)
            out += [Event("citation", sources[n].citation()) for n in new]
        return out

    effort = {"reasoning_effort": s.LLM_REASONING_EFFORT} if s.LLM_REASONING_EFFORT else {}
    async for item in ctx.chain.stream(
        draft.messages,
        scope=scope,
        on_usage=draft.usage.append,
        still_hidden=nothing_shown,
        skipped=skipped,
        **effort,
    ):
        if isinstance(item, StreamStarted):  # the first try, or another one after a failure
            draft.provider, draft.model, draft.text = item.provider, item.model, ""
            live, cited = LiveText(), set()
            continue
        draft.text += item
        for event in events(live.feed(item)):
            yield event
    for event in events(live.finish()):
        yield event


# --- 7. checks --------------------------------------------------------------------------------


def shown_numbers(text: str, valid: Sequence[int]) -> dict[int, int]:
    """{[S#] number: the number the student sees}: 1, 2, ... in order of first citation."""
    order = [int(n) for n in dict.fromkeys(_MARKER.findall(text)) if int(n) in valid]
    order += [n for n in valid if n not in order]
    return {n: i for i, n in enumerate(order, start=1)}


def audience_notes(
    cited: Sequence[Source], asker: profiles.Profile, shown: dict[int, int] | None = None
) -> list[str]:
    """ "Source 2 is for ME students, not ECE." for every cited branch-specific source."""
    told: dict[str, list[int]] = {}
    for s in cited:
        if s.applies.everyone:
            continue
        who = profiles.audience(s.applies)
        if profiles.fit(s.applies, asker) == "other" and asker.programme:
            who += f", not {asker.programme}"
        told.setdefault(who, []).append((shown or {}).get(s.n, s.n))
    return [
        f"Source {numbers[0]} is for {who}."
        if len(numbers) == 1
        else f"Sources {profiles.listed([str(n) for n in numbers])} are for {who}."
        for who, numbers in told.items()
    ]


def finished_part(text: str) -> str:
    """A reply that was cut, without its unfinished end: "exams: 20" reads like a fact."""
    head, _, last = text.rstrip().rpartition("\n")
    if re.search(r"[.!?\])】*]$", last):
        return text
    ends = list(re.finditer(r"[.!?\]](?=\s)", last))
    return (f"{head}\n{last[: ends[-1].end()]}" if ends else head).strip()


def check_draft(draft: Draft, found: Found) -> tuple[Grounded | None, str]:
    """The supported part of the draft, or None and the reason why there is none."""
    sources = found.context.by_number()
    text = finished_part(draft.text) if draft.cut else draft.text
    text = with_brackets(text, {n: s.content for n, s in sources.items()}, found.question)
    cited = check_citations(text, set(sources))
    if looks_not_found(text) or not cited.text:
        return None, "model_not_found"
    notes = found.retrieval.date_notes  # "tomorrow = ...": only then today needs no source
    trusted = " ".join([format_today(found.today), *notes]) if notes else ""
    grounded = ground_answer(
        cited.text, sources, question=found.question, trusted=trusted, quote=True
    )
    if grounded.kept == 0:
        if not grounded.dropped:  # the AI only named what is missing
            return grounded, "model_not_found"
        return grounded, "check_removed" if grounded.dropped_ungrounded else "no_citation"
    return grounded, ""


def not_covered(found: Found, cited: Sequence[Source]) -> list[int]:
    """The pages with the word whose every mention is asked for that the answer does not cite.
    Not read, or read and forgotten by the AI: the student can't see the difference."""
    if not found.reading.pieces:
        return []
    ids = {p.chunk.document_id for p in found.reading.pieces}
    shown = {s.page for s in cited if s.document_id in ids}
    return [page for page in found.reading.word_on if page not in shown]


def gaps(found: Found, cited: Sequence[Source], *, listed: bool, missing: bool) -> list[str]:
    """D107: what was not read for this answer. listed: code checked the list against every row
    of the document. missing: the answer says itself that a part is not in the documents."""
    documents = {h.document.id: h.document for h in found.reading.hits}
    used = {s.document_id: documents[s.document_id] for s in cited if s.document_id in documents}
    every = asks_for_every(found.question)
    notes = [doubtful_note((used[s.document_id], s.page) for s in cited if s.document_id in used)]
    if every or missing:
        notes.append(unread_note(used.values()))
    word = word_to_find(found.question)
    if missed := not_covered(found, cited):
        notes.append(missed_note(word, missed))
    elif every and not listed and not word and not found.reading.whole:
        notes.append(PARTS_ONLY)
    return [n for n in notes if n]


async def checked_answer(ctx: AskContext, found: Found, draft: Draft) -> Outcome:
    """The draft after every check, or an honest "not found"."""
    s = ctx.settings
    grounded, problem = check_draft(draft, found)
    saved = draft.as_saved(s.ANSWER_PROMPT_VERSION)
    checks: dict = {}
    if grounded is not None:
        checks = {
            "dropped_uncited": grounded.dropped_uncited,
            "dropped_ungrounded": grounded.dropped_ungrounded,
            "moved_citations": grounded.moved_citations,
        }
        if grounded.changed:  # counts only: the dropped text may hold personal data (I4)
            log.info("answer_checked", kept=grounded.kept, **checks)
    if ctx.trace is not None:
        ctx.trace |= {"raw_answer": draft.text, "dropped": grounded.dropped if grounded else []}
        ctx.trace["attempts"].append(
            {"provider": draft.provider, "model": draft.model, "raw_answer": draft.text}
        )
    if problem in ("check_removed", "no_citation") and (rows := row_list(found.reading)):
        return await by_code(ctx, rows, found.context, checks=checks, **saved)
    if problem:
        return await nothing_found(ctx, found, reason=problem, checks=checks, **saved)

    sources = found.context.by_number()
    text = fill_in(grounded.text)
    text, added, complete = with_missing_rows(text, found.reading)
    text = "\n\n".join(x for x in (text, forgotten_duration(found.question, text)) if x)
    text = with_left_out_conditions(text, sources)
    cut = draft.cut and not complete
    if added:
        checks["rows_added"] = added
    valid = check_citations(text, set(sources)).valid
    cited = [sources[n] for n in valid]
    contents = [source.content for source in cited]
    shown = shown_numbers(text, valid)
    extra: list[str] = []
    if s.DATE_CHECK:  # D14: never change the document's date; say when its weekday is wrong
        text = with_right_weekdays(text, [*contents, found.question])
        warnings = date_warnings(text, contents)
        checks["date_warnings"] = len(warnings)
        extra += warnings
    if cut:
        extra.append(CUT_MESSAGE)
    if for_whom := audience_notes(cited, found.asker, shown):
        extra.append("\n".join(for_whom))
    missing = missing_parts(grounded.text)
    extra += gaps(found, cited, listed=complete is True, missing=bool(missing))
    text = "\n\n".join([text, *extra])
    citations = await annotate_citations(
        ctx.session,
        ctx.viewer,
        text,
        [source.citation() | {"shown": shown[source.n]} for source in cited],
        preview=ctx.preview_drafts,
    )
    first = ctx.chain.clients_for(DataScope.of(ctx.workspace))[:1]
    note_route(ctx, "ai")
    return Outcome(
        "answer",
        text,
        citations=citations,
        checks=checks,
        backup_provider=[(c.provider, c.model) for c in first] != [(draft.provider, draft.model)],
        partial=bool(missing or not_covered(found, cited)) or cut or complete is False,
        offer_coordinator=bool(missing),
        **saved,
    )


async def by_code(
    ctx: AskContext, text: str, context: Context, *, checks: dict | None = None, **saved
) -> Outcome:
    """An answer that Python wrote from table rows, with the sources it names."""
    note_route(ctx, "code")
    sources = context.by_number()
    valid = check_citations(text, set(sources)).valid
    shown = shown_numbers(text, valid)
    citations = await annotate_citations(
        ctx.session,
        ctx.viewer,
        text,
        [sources[n].citation() | {"shown": shown[n]} for n in valid],
        preview=ctx.preview_drafts,
    )
    return Outcome(
        "answer", text, citations=citations, checks=(checks or {}) | {"by_code": True}, **saved
    )


async def nothing_found(
    ctx: AskContext, found: Found, *, reason: str, checks: dict | None = None, **saved
) -> Outcome:
    """SPEC D12: not a dead end: the closest documents, and what was searched. A question that
    is too vague gets a question back.

    reason (saved in checks): weak_search (nothing close enough, no AI call), model_not_found,
    no_citation, check_removed (there was an answer; the source check took it away)."""
    note_route(ctx, reason)
    checks = (checks or {}) | {"reason": reason}
    suggestions = closest_documents(
        found.retrieval.result.candidates, min_similarity=ctx.settings.SUGGEST_MIN_SIMILARITY
    )
    if suggestions and is_vague(found.question):
        kind, message = "clarify", clarify_message(suggestions)
    elif reason in ("check_removed", "no_citation"):
        kind, message = "not_found", CHECK_REMOVED_MESSAGE
    else:
        kind, message = "not_found", f"{NOT_FOUND_MESSAGE} {await searched_note(ctx)}"
        read = {h.document.id: h.document for h in found.reading.hits}
        if reason == "model_not_found" and (unread := unread_note(read.values())):
            message += f"\n\n{unread}"  # D107: the answer may stand on a page nobody could read
    return Outcome(kind, message, checks=checks, suggestions=suggestions, **saved)


# --- the pipeline -----------------------------------------------------------------------------


def note_route(ctx: AskContext, name: str) -> None:
    """How the question ended, for the staff view and the log (no text, no names)."""
    if ctx.trace is not None:
        ctx.trace["final_route"] = name
    log.info("answer_route", route=name)


async def use_llm(ctx: AskContext) -> bool:
    """Counts one AI call against the daily caps. False = the cap is reached: don't call."""
    return ctx.on_llm_use is None or await ctx.on_llm_use() is not False


async def embed(ctx: AskContext, text: str) -> list[float] | None:
    try:
        (vector,) = await ctx.embedder.embed([without_masked(text) or text])
        return vector
    except EmbeddingError as exc:  # search still runs on keywords
        log.warning("question_embedding_failed", error=str(exc))
        return None


def meta_event(ctx: AskContext, standalone: str) -> Event:
    s = ctx.settings
    return Event(
        "meta",
        {
            "conversation_id": str(ctx.conversation_id),
            "user_message_id": str(ctx.user_message.id),
            "standalone_question": standalone,
            "prompt_version": s.ANSWER_PROMPT_VERSION,
            "mode": "verified_only" if ctx.verified_only else "normal",
            "remaining_today": ctx.remaining_today,
            "daily_limit": s.MEMBER_ASK_PER_DAY if ctx.remaining_today is not None else None,
        },
    )


async def answer_events(ctx: AskContext) -> AsyncIterator[Event]:
    """The stream the API sends. Every ending is saved, also a closed page or a crash."""
    finished = False
    try:
        async for event in _answer(ctx):
            if event.name in ("done", "error"):
                finished = True
            yield event
    except (asyncio.CancelledError, GeneratorExit):
        if not finished:
            log.info("answer_client_gone")
            await save_disconnected(ctx)
        raise
    except Exception:
        log.exception("answer_failed")
        await ctx.session.rollback()
        try:
            yield await finish(ctx, Outcome("error", INTERNAL_MESSAGE, error_code="internal"))
        except Exception:
            log.exception("answer_error_not_saved")
            yield Event("error", {"code": "internal", "message": INTERNAL_MESSAGE})


async def _verified_or(
    ctx: AskContext, question: str, vector: list[float] | None, reason: str, other: Outcome
) -> list[Event]:
    """When the AI cannot be asked: an approved verified answer, else a clear message."""
    use_verified = ctx.verified_matching and not ctx.skip_verified
    if use_verified and (events := await verified_events(ctx, question, vector, reason=reason)):
        return events
    note_route(ctx, reason)
    return [await finish(ctx, other)]


async def _answer(ctx: AskContext) -> AsyncIterator[Event]:
    s = ctx.settings
    scope = DataScope.of(ctx.workspace)
    question = ctx.user_message.content

    # 1. the asker's own records, or someone else's: a fixed reply
    if (kind := classify_personal(question)) is not None:
        ctx.user_message.standalone_question = question
        yield meta_event(ctx, question)
        offer = kind == "refused" and personal_close_call(question)
        yield await finish(ctx, Outcome(kind, personal_reply(kind), offer_coordinator=offer))
        return

    # 2. a follow-up becomes a standalone question; a complete one needs no AI call for that
    history = [] if ctx.verified_only or stands_alone(question) else ctx.history
    if history and not await use_llm(ctx):
        ctx.verified_only, history = True, []  # the cap was reached just now
    rewrite = await rewrite_question(
        ctx.chain,
        scope,
        history,
        question,
        history_limit=s.REWRITE_HISTORY_MESSAGES,
        timeout_seconds=s.REWRITE_TIMEOUT_SECONDS,
    )
    standalone = rewrite.question
    ctx.user_message.standalone_question = standalone
    yield meta_event(ctx, standalone)
    vector = await embed(ctx, standalone)

    # 3. a near-identical question that staff approved: the student's own words first
    if ctx.verified_matching and not ctx.skip_verified:
        events = None
        if rewrite.rewritten:
            events = await verified_events(
                ctx, question, await embed(ctx, question), reason="match"
            )
        if events is None:
            events = await verified_events(ctx, standalone, vector, reason="match")
        if events is not None:
            for event in events:
                yield event
            return
    cap_reached = Outcome("error", cap_message(ctx), error_code="daily_cap")
    if ctx.verified_only:
        for event in await _verified_or(ctx, standalone, vector, "daily_cap", cap_reached):
            yield event
        return

    # 4. search
    found = await find_evidence(ctx, scope, standalone, vector)

    # 5. stop early, without an AI call
    if found.weak:
        yield await finish(ctx, await nothing_found(ctx, found, reason="weak_search"))
        return
    best = found.reading.best.sources
    if found.asker.programme is None and (ask := branch_question(best)):
        places = [
            {k: v for k, v in source.citation().items() if k in SUGGESTION_FIELDS}
            for source in best[:BRANCH_CHECK_TOP]
            if source.applies.programmes
        ]
        yield await finish(ctx, Outcome("clarify", ask, suggestions=places))
        return
    if checked := date_problems(standalone, found.reading):
        outcome = await by_code(ctx, *checked)
    elif counted := duration(standalone, found.reading):
        outcome = await by_code(ctx, counted, found.context)
    else:
        outcome = None
    if outcome is not None:
        yield Event("token", {"text": outcome.content})
        yield await finish(ctx, outcome)
        return
    if not await use_llm(ctx):
        for event in await _verified_or(ctx, standalone, vector, "daily_cap", cap_reached):
            yield event
        return

    # 6. the one AI call
    draft = Draft()
    try:
        async for event in stream_draft(ctx, scope, found, draft):
            yield event
    except AllProvidersFailed as exc:
        log.warning("all_llm_providers_failed", error=str(exc)[:300])
        down = Outcome(
            "error",
            LLM_MESSAGES[exc.reason],
            error_code=f"llm_{exc.reason}",
            retry_after=math.ceil(exc.wait) if exc.wait else None,
        )
        if rows := row_list(found.reading):  # the rows are known without the AI
            down = await by_code(ctx, rows, found.context)
        for event in await _verified_or(ctx, standalone, vector, "outage", down):
            yield event
        return
    except StreamBroken:
        broken = Outcome(
            "error",
            STREAM_BROKEN_MESSAGE,
            error_code="stream_broken",
            **draft.as_saved(s.ANSWER_PROMPT_VERSION),
        )
        yield await finish(ctx, broken)
        return

    # 7 and 8. check, save, done
    yield await finish(ctx, await checked_answer(ctx, found, draft))
