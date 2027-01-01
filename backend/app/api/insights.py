"""Staff insights (SPEC G2) and the weekly blind review CSV (SPEC G3).

- GET /insights: numbers for the last N days (default 7), knowledge gaps, thumbs-down list.
- POST /reviews: picks up to 20 random answers of the last 7 days into a review batch.
- GET /reviews: the latest batches.
- GET /reviews/{id}/answers.csv: staff grade these. Model name and prompt version are NOT in
  it (a blind review); personal data is masked; formula-like cells are escaped.
- GET /reviews/{id}/key.csv: admins only: which model and prompt wrote each row.
Members and guests get 403. Another workspace's batch is 404 (SPEC A1).
"""

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import CurrentUser, SessionDep, require_roles
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.security import utcnow
from app.models import Message, ReviewBatch, Workspace
from app.services.csv_safe import to_csv
from app.services.insights import citation_list, insights, questions_for
from app.services.rag.preprocessing.pii import (
    compile_roll_pattern,
    mask_personal_data,
    workspace_roll_pattern,
)

router = APIRouter(tags=["insights"])
log = get_logger("app.api.insights")

StaffDep = Annotated[CurrentUser, Depends(require_roles("staff", "admin"))]
AdminDep = Annotated[CurrentUser, Depends(require_roles("admin"))]

REVIEW_SIZE = 20
REVIEW_DAYS = 7
REVIEWED_TYPES = ("answer", "verified", "not_found", "clarify")
REVIEW_HEADER = ("id", "question", "answer", "sources", "grade", "note")
KEY_HEADER = (
    "id",
    "message_id",
    "answer_type",
    "provider",
    "model",
    "prompt_version",
    "answered_at",
)
CSV_RESPONSE = {200: {"content": {"text/csv": {"schema": {"type": "string"}}}}}


class SourceRef(BaseModel):
    title: str
    page: int | None


class GapOut(BaseModel):
    question: str
    count: int
    not_found: int
    thumbs_down: int
    examples: list[str]


class ThumbsDownOut(BaseModel):
    message_id: uuid.UUID
    question: str
    answer: str
    answer_type: str | None
    sources: list[SourceRef]
    reason: str | None
    comment: str | None
    created_at: dt.datetime
    escalated: bool


class CommonQuestion(BaseModel):
    question: str
    count: int


class UsedDocument(BaseModel):
    document_id: uuid.UUID
    title: str
    count: int  # answers that cite it


class InsightsOut(BaseModel):
    days: int
    since: dt.datetime
    questions: int
    answers: int
    not_found: int
    thumbs_up: int
    thumbs_down: int
    helpful_rate: float | None
    escalations: int
    escalation_rate: float | None
    median_response_seconds: int | None
    escalations_answered: int
    median_answer_ms: int | None
    knowledge_gaps: list[GapOut]
    common_questions: list[CommonQuestion]  # D84: asked more than once
    used_documents: list[UsedDocument]
    not_found_no_match: int  # the search had nothing close to the question
    not_found_no_answer: int  # pages were read, but the answer was not in them
    thumbs_down_list: list[ThumbsDownOut]


class ReviewOut(BaseModel):
    id: uuid.UUID
    created_at: dt.datetime
    days: int
    count: int


@router.get("/insights", response_model=InsightsOut)
async def get_insights(
    current: StaffDep,
    session: SessionDep,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> InsightsOut:
    """Questions, helpful rate, escalations and knowledge gaps of the last `days` days."""
    data = await insights(session, current.workspace_id, days=days, now=utcnow())
    # SPEC I4 (9C P6): the screen masks personal data like the CSV does.
    roll = workspace_roll_pattern(current.workspace)

    def mask(text: str | None) -> str | None:
        return None if text is None else mask_personal_data(text, roll)

    for gap in data["knowledge_gaps"]:
        gap["question"] = mask(gap["question"])
        gap["examples"] = [mask(x) for x in gap["examples"]]
    for row in data["common_questions"]:
        row["question"] = mask(row["question"])
    for row in data["thumbs_down_list"]:
        for key in ("question", "answer", "comment"):
            row[key] = mask(row[key])
    return InsightsOut(**data)


def _review_out(batch: ReviewBatch) -> ReviewOut:
    return ReviewOut(
        id=batch.id, created_at=batch.created_at, days=batch.days, count=len(batch.items)
    )


@router.post("/reviews", status_code=status.HTTP_201_CREATED, response_model=ReviewOut)
async def create_review(current: StaffDep, session: SessionDep) -> ReviewOut:
    """Pick up to 20 random answers of the last 7 days for a blind review (SPEC G3)."""
    now = utcnow()
    ids = (
        (
            await session.execute(
                select(Message.id)
                .where(
                    Message.workspace_id == current.workspace_id,
                    Message.role == "assistant",
                    Message.answer_type.in_(REVIEWED_TYPES),
                    Message.created_at >= now - dt.timedelta(days=REVIEW_DAYS),
                )
                .order_by(func.random())
                .limit(REVIEW_SIZE)
            )
        )
        .scalars()
        .all()
    )
    if not ids:
        raise AppError(409, "no_answers", "There are no answers from the last 7 days to review.")
    batch = ReviewBatch(
        workspace_id=current.workspace_id,
        created_by=current.user.id,
        days=REVIEW_DAYS,
        items=[{"row": f"R{i:02d}", "message_id": str(m)} for i, m in enumerate(ids, start=1)],
        created_at=now,
    )
    session.add(batch)
    await session.commit()
    log.info("review_batch_created", count=len(ids))
    return _review_out(batch)


@router.get("/reviews", response_model=list[ReviewOut])
async def list_reviews(current: StaffDep, session: SessionDep) -> list[ReviewOut]:
    rows = (
        await session.execute(
            select(ReviewBatch)
            .where(ReviewBatch.workspace_id == current.workspace_id)
            .order_by(ReviewBatch.created_at.desc())
            .limit(20)
        )
    ).scalars()
    return [_review_out(b) for b in rows]


async def _batch_messages(
    session, current: CurrentUser, review_id: uuid.UUID
) -> tuple[ReviewBatch, list[tuple[str, Message | None]]]:
    batch = await session.scalar(
        select(ReviewBatch).where(
            ReviewBatch.id == review_id, ReviewBatch.workspace_id == current.workspace_id
        )
    )
    if batch is None:
        raise AppError(404, "not_found", "Review not found.")
    ids = [uuid.UUID(item["message_id"]) for item in batch.items]
    found = {
        m.id: m
        for m in (
            await session.execute(
                select(Message).where(
                    Message.workspace_id == current.workspace_id, Message.id.in_(ids)
                )
            )
        ).scalars()
    }
    # An answer deleted since (privacy deletion, SPEC I4) leaves an empty row.
    return batch, [(item["row"], found.get(uuid.UUID(item["message_id"]))) for item in batch.items]


def _csv(name: str, text: str) -> Response:
    return Response(
        content="﻿" + text,  # BOM: Excel on Windows opens the file as UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/reviews/{review_id}/answers.csv", responses=CSV_RESPONSE, response_class=Response)
async def review_csv(review_id: uuid.UUID, current: StaffDep, session: SessionDep) -> Response:
    """The blind review sheet: no model name or prompt version; personal data masked."""
    batch, items = await _batch_messages(session, current, review_id)
    workspace = await session.get(Workspace, current.workspace_id)
    roll = compile_roll_pattern((workspace.settings or {}).get("roll_number_pattern"))
    asked = await questions_for(session, current.workspace_id, [m for _, m in items if m])

    def mask(text: str) -> str:
        return mask_personal_data(text, roll)

    rows = []
    for row_id, m in items:
        if m is None:
            rows.append([row_id, "", "(deleted)", "", "", ""])
            continue
        sources = "; ".join(
            s["title"] + (f" p{s['page']}" if s["page"] else "") for s in citation_list(m.citations)
        )
        rows.append([row_id, mask(asked.get(m.id, "")), mask(m.content), sources, "", ""])
    day = batch.created_at.date().isoformat()
    return _csv(f"askdesk-review-{day}.csv", to_csv(REVIEW_HEADER, rows))


@router.get("/reviews/{review_id}/key.csv", responses=CSV_RESPONSE, response_class=Response)
async def review_key(review_id: uuid.UUID, current: AdminDep, session: SessionDep) -> Response:
    """Admins only: which provider, model and prompt version wrote each review row."""
    batch, items = await _batch_messages(session, current, review_id)
    rows = [
        [
            row_id,
            m.id if m else "",
            m.answer_type if m else "",
            m.provider if m else "",
            m.model if m else "",
            m.prompt_version if m else "",
            m.created_at.isoformat() if m else "",
        ]
        for row_id, m in items
    ]
    log.info("review_key_downloaded")
    day = batch.created_at.date().isoformat()
    return _csv(f"askdesk-review-{day}-key.csv", to_csv(KEY_HEADER, rows))
