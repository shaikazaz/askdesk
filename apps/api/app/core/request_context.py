"""Request context middleware (pure ASGI, so it is safe for streaming responses).

For every HTTP request it:
- picks a request_id (a safe incoming X-Request-ID, or a new random one),
- binds it to structlog so every log line carries it,
- adds the X-Request-ID response header,
- writes one access-log line,
- turns any unexpected exception into a 500 in our error format (no stack trace to the client).
"""

import re
import time
import uuid

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import INTERNAL_ERROR_MESSAGE, error_response

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

log = structlog.stdlib.get_logger("app.request")


def pick_request_id(incoming: str | None) -> str:
    if incoming and _SAFE_REQUEST_ID.fullmatch(incoming):
        return incoming
    return uuid.uuid4().hex


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = pick_request_id(Headers(scope=scope).get(REQUEST_ID_HEADER))
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        status_code = 500
        response_started = False

        async def send_with_header(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        started_at = time.perf_counter()
        try:
            await self.app(scope, receive, send_with_header)
        except ClientDisconnect:
            # 9G: the tab closed or the phone locked mid-response: normal, not a crash (the
            # answer saved its own "closed mid-answer" row); nothing more to send
            log.info("client_disconnected", method=scope["method"], path=scope["path"])
        except Exception:
            log.exception("unhandled_exception", method=scope["method"], path=scope["path"])
            if response_started:
                raise  # too late to send a clean error; let the server close the connection
            response = error_response(500, "internal_error", INTERNAL_ERROR_MESSAGE, request_id)
            await response(scope, receive, send_with_header)
        finally:
            log.info(
                "request",
                method=scope["method"],
                path=scope["path"],  # path only: query strings may hold personal data
                status=status_code,
                duration_ms=round((time.perf_counter() - started_at) * 1000, 1),
            )
            structlog.contextvars.clear_contextvars()
