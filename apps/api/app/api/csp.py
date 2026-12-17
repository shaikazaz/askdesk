"""CSP violation reports from browsers (SPEC I2): POST /csp-report.

Browsers send these on their own, without cookies we could check, so there is no login and
no CSRF check (it changes nothing but a log line). Defences instead: an 8 KB body limit, a
per-IP rate limit, and a log line with only the violated directive and the blocked URL's
origin (a path or query string could hold a token or personal data; cookies are never read).
Both formats are accepted: `report-uri` (application/csp-report) and the Reporting API
(application/reports+json, a list of reports).
"""

import json
import re
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, Response, status

from app.api.deps import RedisDep, SettingsDep
from app.core import ratelimit
from app.core.errors import AppError
from app.core.logging import get_logger

router = APIRouter(tags=["security"])
log = get_logger("app.csp")

MAX_REPORT_BYTES = 8 * 1024
MAX_REPORTS_LOGGED = 5
_DIRECTIVE = re.compile(r"^[a-z-]{1,40}$")
_KEYWORDS = {"inline", "eval", "self", "data", "blob", "wasm-eval", "trusted-types-policy"}


class ReportTooLarge(AppError):
    def __init__(self) -> None:
        super().__init__(413, "payload_too_large", "Report too large.")


async def read_limited(request: Request, limit: int) -> bytes:
    """The body, refusing more than `limit` bytes (even without a Content-Length header)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise ReportTooLarge()
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > limit:
            raise ReportTooLarge()
    return bytes(body)


def safe_directive(value: Any) -> str:
    """The directive name only ("script-src-elem"), never the policy text after it."""
    if not isinstance(value, str):
        return "unknown"
    name = value.strip().split(" ", 1)[0].lower()
    return name if _DIRECTIVE.fullmatch(name) else "unknown"


def mask_url(value: Any) -> str:
    """Keep the scheme and host of a blocked URL; drop the path, query, fragment and any
    user:password. Keywords (inline, eval, data) stay as they are."""
    if not isinstance(value, str) or not value:
        return "none"
    text = value.strip()
    if text.lower() in _KEYWORDS:
        return text.lower()
    parts = urlsplit(text)
    if parts.scheme in {"http", "https", "ws", "wss"} and parts.hostname:
        port = f":{parts.port}" if parts.port else ""
        return f"{parts.scheme}://{parts.hostname}{port}"[:120]
    if parts.scheme and re.fullmatch(r"[a-z][a-z0-9+.-]{0,20}", parts.scheme):
        return f"{parts.scheme}:"  # data:, blob:, chrome-extension: ...
    return "other"


def extract_reports(payload: Any) -> list[tuple[str, str]]:
    """(directive, masked blocked URL) pairs from either report format."""
    items: list[dict] = []
    if isinstance(payload, dict) and isinstance(payload.get("csp-report"), dict):
        body = payload["csp-report"]
        items.append(
            {
                "directive": body.get("effective-directive") or body.get("violated-directive"),
                "blocked": body.get("blocked-uri"),
            }
        )
    elif isinstance(payload, list):
        for report in payload[:MAX_REPORTS_LOGGED]:
            if isinstance(report, dict) and isinstance(report.get("body"), dict):
                body = report["body"]
                items.append(
                    {
                        "directive": body.get("effectiveDirective")
                        or body.get("violatedDirective"),
                        "blocked": body.get("blockedURL"),
                    }
                )
    return [(safe_directive(i["directive"]), mask_url(i["blocked"])) for i in items]


@router.post(
    "/csp-report",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Receive a browser's CSP violation report (no login; logged without personal data)",
)
async def csp_report(request: Request, redis: RedisDep, settings: SettingsDep) -> Response:
    await ratelimit.hit(
        redis, "csp_report", ratelimit.client_ip(request), settings.CSP_REPORTS_PER_MINUTE, 60
    )
    raw = await read_limited(request, MAX_REPORT_BYTES)
    try:
        payload = json.loads(raw) if raw else None
    except (ValueError, UnicodeDecodeError):
        payload = None
    reports = extract_reports(payload)
    if not reports:
        log.info("csp_report_unreadable", size=len(raw))
    for directive, blocked in reports:
        log.warning("csp_violation", directive=directive, blocked=blocked)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
