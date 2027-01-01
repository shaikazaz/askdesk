"""Staff insights (SPEC G2): what students asked in the last days and how well it went.

Every number comes from the viewer's own workspace (SPEC A1):
- questions         questions asked (user messages)
- helpful_rate      thumbs-up / (thumbs-up + thumbs-down), in %
- escalation_rate   escalations created / questions, in %
- median_response   escalations answered in the period: answered_at - created_at
- median_answer_ms  how long AskDesk took to answer (messages.latency_ms)
- knowledge gaps    questions that ended "not found" or got a thumbs-down, grouped by
                    similar wording (shared content words), biggest group first
- thumbs-down list  the question, the answer, its sources, the reason and the note
Asker names and emails are never shown here.
"""

import datetime as dt
import re
import statistics
import uuid
from dataclasses import dataclass, field

from sqlalchemy import String, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, Escalation, Feedback, Message
from app.services.documents.library import used_counts

_STOP = """a an the is are was were be been am do does did to of in on at for from by with and or
    what when where which who whom why how can could will would should shall may might must i
    me my we our you your it its this that these those there any some all about please tell
    know want need get got hai kya kab ka ki ke ko se mein me h"""
STOP_WORDS = frozenset(_STOP.split())
_WORD = re.compile(r"[a-z0-9]+")
GAP_SIMILARITY = 0.5  # Jaccard overlap of content words to join a group
MAX_GAPS = 20
MAX_THUMBS_DOWN = 50
MAX_RECENT = 1000


def content_words(text: str) -> frozenset[str]:
    words = set()
    for word in _WORD.findall(text.lower()):
        if word in STOP_WORDS or len(word) < 2:
            continue
        if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]  # holidays -> holiday
        words.add(word)
    return frozenset(words)


def similar(a: frozenset[str], b: frozenset[str]) -> bool:
    if not a or not b:
        return a == b
    return len(a & b) / len(a | b) >= GAP_SIMILARITY


@dataclass
class GapGroup:
    question: str  # the first (newest) wording seen
    words: frozenset[str]
    count: int = 0
    not_found: int = 0
    thumbs_down: int = 0
    examples: list[str] = field(default_factory=list)


def group_gaps(items: list[tuple]) -> list[GapGroup]:
    """items: (question, "not_found" | "thumbs_down"[, answer id]), newest first.

    9C2 TR6: one answer that was "not found" AND got a thumbs-down is ONE gap (counted once,
    both kinds noted), not two."""
    groups: list[GapGroup] = []
    seen: dict[object, GapGroup] = {}
    for item in items:
        question, kind = item[0], item[1]
        answer_id = item[2] if len(item) > 2 else None
        if answer_id is not None and answer_id in seen:
            group = seen[answer_id]
            setattr(group, kind, getattr(group, kind) + 1)
            continue
        words = content_words(question)
        group = next((g for g in groups if similar(g.words, words)), None)
        if group is None:
            group = GapGroup(question=question, words=words)
            groups.append(group)
        if answer_id is not None:
            seen[answer_id] = group
        group.count += 1
        setattr(group, kind, getattr(group, kind) + 1)
        if question not in group.examples and len(group.examples) < 5:
            group.examples.append(question)
    return sorted(groups, key=lambda g: -g.count)[:MAX_GAPS]


def group_questions(questions: list[str], limit: int = 10) -> list[dict]:
    """D84: what is asked most, similar wordings together. Only questions asked more than
    once are "common"; the newest wording is shown."""
    items = [(q, "asked") for q in questions]
    groups: list[tuple[str, frozenset[str], list[int]]] = []
    for question, _ in items:
        words = content_words(question)
        group = next((g for g in groups if similar(g[1], words)), None)
        if group is None:
            groups.append((question, words, [1]))
        else:
            group[2][0] += 1
    common = [{"question": q, "count": n[0]} for q, _, n in groups if n[0] > 1]
    return sorted(common, key=lambda g: -g["count"])[:limit]


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


async def questions_for(
    session: AsyncSession, workspace_id: uuid.UUID, answers: list[Message]
) -> dict[uuid.UUID, str]:
    """The question each answer replied to: the latest user message before it in its
    conversation (the rewritten standalone question when there is one)."""
    if not answers:
        return {}
    conversation_ids = {a.conversation_id for a in answers}
    rows = (
        await session.execute(
            select(Message)
            .where(
                Message.workspace_id == workspace_id,
                Message.role == "user",
                Message.conversation_id.in_(conversation_ids),
            )
            .order_by(Message.created_at)
        )
    ).scalars()
    by_conversation: dict[uuid.UUID, list[Message]] = {}
    for m in rows:
        by_conversation.setdefault(m.conversation_id, []).append(m)
    out = {}
    for answer in answers:
        asked = [
            m
            for m in by_conversation.get(answer.conversation_id, [])
            if m.created_at <= answer.created_at
        ]
        if asked:
            out[answer.id] = asked[-1].standalone_question or asked[-1].content
    return out


def citation_list(citations: list) -> list[dict]:
    return [
        {"title": c.get("title") or "", "page": c.get("page")}
        for c in citations or []
        if isinstance(c, dict)
    ]


async def insights(
    session: AsyncSession, workspace_id: uuid.UUID, *, days: int, now: dt.datetime
) -> dict:
    since = now - dt.timedelta(days=days)
    # 9G TR7: staff draft previews and "Not my question" re-asks are not student questions
    in_ws = (Message.workspace_id == workspace_id) & Message.origin.is_(None)
    questions = await session.scalar(
        select(func.count()).where(in_ws, Message.role == "user", Message.created_at >= since)
    )
    answer_rows = (
        await session.execute(
            select(Message.answer_type, Message.latency_ms, Message.model).where(
                in_ws, Message.role == "assistant", Message.created_at >= since
            )
        )
    ).all()
    latencies = [ms for _, ms, _ in answer_rows if ms is not None]
    not_found_count = sum(t == "not_found" for t, _, _ in answer_rows)

    ratings = dict(
        (
            await session.execute(
                select(Feedback.rating, func.count())
                .join(Message, Message.id == Feedback.message_id)
                .where(Feedback.workspace_id == workspace_id, Feedback.updated_at >= since, in_ws)
                .group_by(Feedback.rating)
            )
        ).all()
    )
    up, down = ratings.get("up", 0), ratings.get("down", 0)

    escalations = await session.scalar(
        select(func.count()).where(
            Escalation.workspace_id == workspace_id, Escalation.created_at >= since
        )
    )
    # 9C2 TR7: the rate is "answers sent to a coordinator" per answer; questions typed
    # straight into "Ask a coordinator" (no answer) pushed it above 100%.
    from_answers = await session.scalar(
        select(func.count()).where(
            Escalation.workspace_id == workspace_id,
            Escalation.created_at >= since,
            Escalation.message_id.is_not(None),
        )
    )
    answered = (
        await session.execute(
            select(Escalation.created_at, Escalation.answered_at).where(
                Escalation.workspace_id == workspace_id,
                Escalation.answered_at.is_not(None),
                Escalation.answered_at >= since,
            )
        )
    ).all()
    response_seconds = [int((a - c).total_seconds()) for c, a in answered]

    # Thumbs-down answers (with the answer and its sources) and not-found answers.
    down_rows = (
        await session.execute(
            select(Feedback, Message)
            .join(Message, Message.id == Feedback.message_id)
            .where(
                Feedback.workspace_id == workspace_id,
                Feedback.rating == "down",
                Feedback.updated_at >= since,
                in_ws,
            )
            .order_by(Feedback.updated_at.desc())
            .limit(MAX_THUMBS_DOWN)
        )
    ).all()
    not_found = list(
        (
            await session.execute(
                select(Message)
                .where(
                    in_ws,
                    Message.role == "assistant",
                    Message.answer_type == "not_found",
                    Message.created_at >= since,
                )
                .order_by(Message.created_at.desc())
                .limit(500)
            )
        ).scalars()
    )
    asked = await questions_for(session, workspace_id, [m for _, m in down_rows] + not_found)
    escalated = set(
        (
            await session.execute(
                select(Escalation.message_id).where(
                    Escalation.workspace_id == workspace_id,
                    Escalation.message_id.in_([m.id for _, m in down_rows]),
                )
            )
        ).scalars()
    )
    gap_items = [(asked[m.id], "not_found", m.id) for m in not_found if m.id in asked]
    gap_items += [(asked[m.id], "thumbs_down", m.id) for _, m in down_rows if m.id in asked]

    # D84: what is asked most, and which documents the answers use most
    recent = await session.execute(
        select(func.coalesce(Message.standalone_question, Message.content))
        .where(in_ws, Message.role == "user", Message.created_at >= since)
        .order_by(Message.created_at.desc())
        .limit(MAX_RECENT)
    )
    used = used_counts(workspace_id, since)
    used_rows = await session.execute(
        select(Document.id, Document.title, used.c.times)
        .join(used, used.c.doc == cast(Document.id, String))
        .where(Document.workspace_id == workspace_id)
        .order_by(used.c.times.desc(), Document.title)
        .limit(10)
    )
    # "not found" without a model: the search had nothing close enough, no AI was asked
    no_match = sum(t == "not_found" and model is None for t, _, model in answer_rows)

    def median(values: list[int]) -> int | None:
        return int(statistics.median(values)) if values else None

    return {
        "days": days,
        "since": since,
        "questions": questions or 0,
        "answers": len(answer_rows),
        "not_found": not_found_count,
        "thumbs_up": up,
        "thumbs_down": down,
        "helpful_rate": _pct(up, up + down),
        "escalations": escalations or 0,
        "escalation_rate": _pct(min(from_answers or 0, len(answer_rows)), len(answer_rows)),
        "median_response_seconds": median(response_seconds),
        "escalations_answered": len(response_seconds),
        "median_answer_ms": median(latencies),
        "knowledge_gaps": [
            {
                "question": g.question,
                "count": g.count,
                "not_found": g.not_found,
                "thumbs_down": g.thumbs_down,
                "examples": g.examples,
            }
            for g in group_gaps(gap_items)
        ],
        "common_questions": group_questions([q for (q,) in recent.all()]),
        "used_documents": [
            {"document_id": i, "title": title, "count": n} for i, title, n in used_rows.all()
        ],
        "not_found_no_match": no_match,
        "not_found_no_answer": not_found_count - no_match,
        "thumbs_down_list": [
            {
                "message_id": m.id,
                "question": asked.get(m.id, ""),
                "answer": m.content,
                "answer_type": m.answer_type,
                "sources": citation_list(m.citations),
                "reason": f.reason,
                "comment": f.comment,
                "created_at": f.updated_at,
                "escalated": m.id in escalated,
            }
            for f, m in down_rows
        ],
    }
