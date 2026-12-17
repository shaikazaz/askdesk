"""Security headers on every API response, errors included (SPEC I2).

- nosniff, a strict referrer policy, camera/microphone/geolocation off, a same-origin opener.
- API responses are JSON (or an SSE stream): `default-src 'none'` lets a browser run nothing
  from them even if one is opened directly, and `frame-ancestors 'none'` stops framing.
- HSTS only when ENV=production: on http://localhost it would teach the browser to force
  HTTPS for "localhost" for a year.
The web app's own CSP is set by the web server (vite preview for e2e, Caddy in production).
Pure ASGI, so streaming is not buffered.
"""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

API_CSP = "default-src 'none'; frame-ancestors 'none'"
HSTS = "max-age=31536000; includeSubDomains"
BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}
# The interactive API docs (development only; off in production) load Swagger UI scripts
# from a CDN, which `default-src 'none'` would block.
DEV_DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect"})


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, production: bool) -> None:
        self.app = app
        self.production = production

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        with_csp = self.production or scope["path"] not in DEV_DOCS_PATHS

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in BASE_HEADERS.items():
                    headers[name] = value
                if with_csp:
                    headers["Content-Security-Policy"] = API_CSP
                if self.production:
                    headers["Strict-Transport-Security"] = HSTS
            await send(message)

        await self.app(scope, receive, send_with_headers)
