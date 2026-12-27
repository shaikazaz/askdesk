from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthOut(BaseModel):
    status: Literal["ok", "old_code"]


@router.get("/health", response_model=HealthOut)
def health(request: Request, response: Response) -> HealthOut:
    """Liveness check: the API process is up. It does not touch the database. In development it
    is 503 "old_code" while the process runs older code than the files on the disk, so
    `docker compose ps` shows "unhealthy" (core/code_version.py)."""
    code = request.app.state.code_check
    if code is not None and code.is_old():
        response.status_code = 503
        return HealthOut(status="old_code")
    return HealthOut(status="ok")
