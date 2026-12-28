"""Glossary endpoints (SPEC D8): staff and admins list, add, edit and delete the
abbreviations of their own workspace. Each change is audited. Members and guests: 403."""

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import CurrentUser, SessionDep, require_roles
from app.core.errors import AppError
from app.models import GlossaryTerm
from app.services import audit
from app.services.rag.query.glossary import MAX_TERMS, TERM_PATTERN, term_key

router = APIRouter(prefix="/glossary", tags=["glossary"])
StaffDep = Annotated[CurrentUser, Depends(require_roles("staff", "admin"))]
NOT_FOUND = "Glossary term not found."


class GlossaryIn(BaseModel):
    term: str = Field(min_length=1, max_length=40, description='e.g. "OD" or "mid-sem"')
    expansion: str = Field(min_length=1, max_length=200, description='e.g. "on-duty"')


class GlossaryPatch(BaseModel):
    term: str | None = Field(default=None, min_length=1, max_length=40)
    expansion: str | None = Field(default=None, min_length=1, max_length=200)


class GlossaryOut(BaseModel):
    id: uuid.UUID
    term: str
    expansion: str
    updated_at: dt.datetime


def _out(row: GlossaryTerm) -> GlossaryOut:
    return GlossaryOut(id=row.id, term=row.term, expansion=row.expansion, updated_at=row.updated_at)


def _clean_term(raw: str) -> str:
    term = " ".join(raw.split())
    if not TERM_PATTERN.fullmatch(term):
        raise AppError(
            422,
            "bad_term",
            "A term starts with a letter or digit and uses only letters, digits, spaces "
            "and . ' & / -",
        )
    return term


def _clean_expansion(raw: str) -> str:
    expansion = " ".join(raw.split())
    if not expansion:
        raise AppError(422, "validation_error", "The meaning can't be empty.")
    return expansion


async def _get(session, current: CurrentUser, term_id: uuid.UUID) -> GlossaryTerm:
    row = await session.scalar(
        select(GlossaryTerm).where(
            GlossaryTerm.id == term_id, GlossaryTerm.workspace_id == current.workspace_id
        )
    )
    if row is None:
        raise AppError(404, "not_found", NOT_FOUND)
    return row


async def _taken(session, current: CurrentUser, key: str, but: uuid.UUID | None = None) -> bool:
    query = select(GlossaryTerm.id).where(
        GlossaryTerm.workspace_id == current.workspace_id, GlossaryTerm.term_key == key
    )
    if but is not None:
        query = query.where(GlossaryTerm.id != but)
    return await session.scalar(query) is not None


DUPLICATE = AppError(409, "duplicate_term", "This term is already in the glossary.")


@router.get("", response_model=list[GlossaryOut])
async def list_terms(current: StaffDep, session: SessionDep) -> list[GlossaryOut]:
    """Every term of your workspace, A to Z."""
    rows = await session.execute(
        select(GlossaryTerm)
        .where(GlossaryTerm.workspace_id == current.workspace_id)
        .order_by(GlossaryTerm.term_key)
    )
    return [_out(r) for r in rows.scalars()]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=GlossaryOut)
async def add_term(body: GlossaryIn, current: StaffDep, session: SessionDep) -> GlossaryOut:
    """Add a term and its meaning. Questions that use it are also searched with the meaning."""
    term, expansion = _clean_term(body.term), _clean_expansion(body.expansion)
    count = await session.scalar(
        select(func.count()).where(GlossaryTerm.workspace_id == current.workspace_id)
    )
    if (count or 0) >= MAX_TERMS:
        raise AppError(409, "glossary_full", f"The glossary can hold at most {MAX_TERMS} terms.")
    if await _taken(session, current, term_key(term)):
        raise DUPLICATE
    row = GlossaryTerm(
        workspace_id=current.workspace_id,
        term=term,
        term_key=term_key(term),
        expansion=expansion,
        created_by=current.user.id,
    )
    session.add(row)
    await session.flush()
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="glossary_add",
        target_type="glossary_term",
        target_id=row.id,
        details={"term": term, "expansion": expansion},
    )
    await session.commit()
    await session.refresh(row)
    return _out(row)


@router.patch("/{term_id}", response_model=GlossaryOut)
async def edit_term(
    term_id: uuid.UUID, body: GlossaryPatch, current: StaffDep, session: SessionDep
) -> GlossaryOut:
    """Change a term or its meaning."""
    row = await _get(session, current, term_id)
    before = {"term": row.term, "expansion": row.expansion}
    if body.term is not None:
        term = _clean_term(body.term)
        if await _taken(session, current, term_key(term), but=row.id):
            raise DUPLICATE
        row.term, row.term_key = term, term_key(term)
    if body.expansion is not None:
        row.expansion = _clean_expansion(body.expansion)
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="glossary_edit",
        target_type="glossary_term",
        target_id=row.id,
        details={"before": before, "after": {"term": row.term, "expansion": row.expansion}},
    )
    await session.commit()
    await session.refresh(row)
    return _out(row)


@router.delete("/{term_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_term(term_id: uuid.UUID, current: StaffDep, session: SessionDep) -> Response:
    """Remove a term."""
    row = await _get(session, current, term_id)
    audit.record(
        session,
        workspace_id=current.workspace_id,
        actor_user_id=current.user.id,
        action="glossary_delete",
        target_type="glossary_term",
        target_id=row.id,
        details={"term": row.term, "expansion": row.expansion},
    )
    await session.delete(row)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
