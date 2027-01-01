"""No caching of API responses (SPEC K2): browsers and proxies must never store them.

Answers, documents and /me hold private data. `Cache-Control: no-store` tells the browser,
any proxy and the installed web app not to keep a copy. A response that already chose its
own Cache-Control (the answer stream) keeps it. Pure ASGI, so streaming is not buffered.
"""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

NO_STORE = "no-store"


class NoStoreMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if "cache-control" not in headers:
                    headers["Cache-Control"] = NO_STORE
            await send(message)

        await self.app(scope, receive, send_no_store)
