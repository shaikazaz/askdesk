"""What needs a staff member today (D84): counts of documents and open work."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from app.api.deps import CurrentUser, SessionDep, require_roles
from app.models import Document, Escalation, VerifiedAnswer
from app.models.document import DOCUMENT_STATUSES

router = APIRouter(tags=["insights"])

StaffDep = Annotated[CurrentUser, Depends(require_roles("staff", "admin"))]


class OverviewOut(BaseModel):
    documents: int  # every document in any status
    by_status: dict[str, int]
    personal_data_to_check: int  # drafts with personal data nobody confirmed yet
    open_escalations: int  # nobody answered yet (open or taken)
    unassigned_escalations: int
    answers_to_approve: int
    answers_to_review: int  # verified answers whose source changed


@router.get("/overview", response_model=OverviewOut)
async def overview(current: StaffDep, session: SessionDep) -> OverviewOut:
    ws = current.workspace_id

    async def counts(column, *where) -> dict[str, int]:
        rows = await session.execute(select(column, func.count()).where(*where).group_by(column))
        return {k: n for k, n in rows.all()}

    documents = await counts(Document.status, Document.workspace_id == ws)
    escalations = await counts(Escalation.status, Escalation.workspace_id == ws)
    verified = await counts(VerifiedAnswer.status, VerifiedAnswer.workspace_id == ws)
    to_check = await session.scalar(
        select(func.count()).where(
            Document.workspace_id == ws,
            Document.status == "draft",
            Document.pii_confirmed_at.is_(None),
            # JSON null and SQL NULL both mean "no findings"
            ~or_(
                Document.pii_findings.is_(None),
                func.jsonb_typeof(Document.pii_findings) == "null",
            ),
        )
    )
    return OverviewOut(
        documents=sum(documents.values()),
        by_status={s: documents.get(s, 0) for s in DOCUMENT_STATUSES},
        personal_data_to_check=to_check or 0,
        open_escalations=escalations.get("open", 0) + escalations.get("in_progress", 0),
        unassigned_escalations=escalations.get("open", 0),
        answers_to_approve=verified.get("proposed", 0),
        answers_to_review=verified.get("needs_review", 0),
    )
