"""SPEC J1: the visitor's real IP behind a reverse proxy (Caddy in production).

Every request reaches the API from Caddy's address, so without this all visitors would share
one IP for the per-IP limits (guests, logins, sign-up). X-Forwarded-For is trusted only when
the direct peer is in TRUSTED_PROXY_IPS; then the right-most address that is not a trusted
proxy is the visitor (Caddy replaces the header by default, and a visitor's own header can
only appear to the left of the real address). Anything unparsable keeps the peer address.
"""

import ipaddress
from collections.abc import Sequence

from starlette.types import ASGIApp, Receive, Scope, Send

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_networks(values: Sequence[str]) -> list[Network]:
    return [ipaddress.ip_network(v.strip(), strict=False) for v in values if v.strip()]


class TrustedProxyMiddleware:
    def __init__(self, app: ASGIApp, trusted: Sequence[str]) -> None:
        self.app = app
        self.networks = parse_networks(trusted)

    def _is_proxy(self, host: str) -> bool:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return False
        return any(address in network for network in self.networks)

    def _visitor(self, scope: Scope) -> str | None:
        values = [v for k, v in scope.get("headers", []) if k == b"x-forwarded-for"]
        hops = [h.strip() for h in b",".join(values).decode("latin-1").split(",") if h.strip()]
        for hop in reversed(hops):
            try:
                ipaddress.ip_address(hop)
            except ValueError:
                return None  # junk in the chain: don't guess
            if not self._is_proxy(hop):
                return hop
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        client = scope.get("client")
        if scope["type"] in ("http", "websocket") and client and self._is_proxy(client[0]):
            visitor = self._visitor(scope)
            if visitor is not None:
                scope = dict(scope)
                scope["client"] = (visitor, client[1])
        await self.app(scope, receive, send)
