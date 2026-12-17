"""Refuse NUL characters in query strings and JSON bodies (found by the SPEC I1 tests).

PostgreSQL text can't hold U+0000: `/search?q=%00` or a question containing "\\u0000" made
the database raise "invalid byte sequence" and the API answered 500. No real question,
title or note contains it, so it is refused at the edge with a clean 422 for every endpoint.
File uploads (multipart) are not touched: PDFs contain NUL bytes.
"""

import re

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import current_request_id, error_response

NUL_MESSAGE = "The text contains a character that isn't allowed (NUL)."
_QUERY_NUL = re.compile(rb"%00", re.I)
# In JSON a NUL inside a string is written \u0000 (a raw 0x00 byte is invalid JSON anyway).
_JSON_NUL = re.compile(rb"\\u0000|\x00", re.I)


class RejectNulMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if _QUERY_NUL.search(scope.get("query_string", b"")) or "\x00" in scope["path"]:
            await self._refuse(scope, receive, send)
            return
        content_type = Headers(scope=scope).get("content-type", "")
        if "json" not in content_type.lower():
            await self.app(scope, receive, send)
            return
        # JSON bodies are small (the largest field is 20,000 characters): read it, check it,
        # then hand the same bytes to the app.
        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                await self.app(scope, _replay([message], receive), send)
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
        if _JSON_NUL.search(body):
            await self._refuse(scope, receive, send)
            return
        replay = _replay([{"type": "http.request", "body": bytes(body)}], receive)
        await self.app(scope, replay, send)

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send) -> None:
        request_id = scope.get("state", {}).get("request_id") or current_request_id()
        response = error_response(422, "validation_error", NUL_MESSAGE, request_id)
        await response(scope, receive, send)


def _replay(messages: list[Message], original: Receive) -> Receive:
    """Give the buffered messages first, then the real channel (a streaming answer listens
    on it for the browser disconnecting)."""
    pending = list(messages)

    async def receive() -> Message:
        if pending:
            return pending.pop(0)
        return await original()

    return receive
