from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthOut(BaseModel):
    status: Literal["ok"]


@router.get("/health", response_model=HealthOut)
async def health() -> HealthOut:
    """Liveness check: the API process is up. It does not touch the database."""
    return HealthOut(status="ok")
