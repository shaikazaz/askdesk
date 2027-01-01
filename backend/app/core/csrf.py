"""Double-submit CSRF check (SPEC A4).

At login the server sets a random `csrf_token` cookie that JavaScript can read. For every
state-changing request (POST, PUT, PATCH, DELETE) the web app copies it into the
X-CSRF-Token header. Another site can make the browser send our cookies, but it cannot read
them, so it cannot copy the value into the header.

Exempt (no session exists yet): signup, login, the login's 2FA step, verify email, password
reset, guest session. The 2FA step's pending cookie is SameSite=Lax and path-limited, so
another site can't send it with a cross-site POST. Also exempt: /csp-report (browsers send
CSP violation reports without our header; it only writes a log line, SPEC I2).
This is a pure ASGI middleware, so it also covers every endpoint added later.
"""

import hmac
import re

from starlette.datastructures import Headers
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import current_request_id, error_response

CSRF_COOKIE = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_MESSAGE = "Your session check failed. Please reload the page and try again."

_SLUG = r"[a-z0-9][a-z0-9-]{1,39}"
EXEMPT_PATHS = [
    re.compile(rf"^/w/{_SLUG}/auth/signup$"),
    re.compile(rf"^/w/{_SLUG}/auth/login$"),
    re.compile(rf"^/w/{_SLUG}/auth/password-reset$"),
    re.compile(r"^/auth/verify-email$"),
    re.compile(r"^/auth/password-reset/confirm$"),
    re.compile(r"^/auth/guest$"),
    re.compile(r"^/auth/2fa/verify$"),
    re.compile(r"^/csp-report$"),
]


def is_exempt(path: str) -> bool:
    return any(p.fullmatch(path) for p in EXEMPT_PATHS)


def csrf_ok(cookie_value: str | None, header_value: str | None) -> bool:
    if not cookie_value or not header_value:
        return False
    return hmac.compare_digest(cookie_value.encode(), header_value.encode())


class CSRFMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"] in UNSAFE_METHODS
            and not is_exempt(scope["path"])
        ):
            headers = Headers(scope=scope)
            cookies = cookie_parser(headers.get("cookie", ""))
            if not csrf_ok(cookies.get(CSRF_COOKIE), headers.get(CSRF_HEADER)):
                request_id = scope.get("state", {}).get("request_id") or current_request_id()
                response = error_response(403, "csrf_failed", CSRF_MESSAGE, request_id)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
