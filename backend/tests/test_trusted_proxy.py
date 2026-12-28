"""SPEC J1 (Prompt 10 prep): behind Caddy every request comes from Caddy's address, so per-IP
limits (guests, logins) would be shared by every visitor. X-Forwarded-For is used only when the
direct peer is a trusted proxy (TRUSTED_PROXY_IPS), and then the right-most address that is not
a trusted proxy counts (a visitor can't pick their IP by sending the header themselves)."""

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from app.core.config import Settings
from app.core.proxy import TrustedProxyMiddleware
from app.core.ratelimit import client_ip

CADDY = "172.30.0.10"


async def _echo(request: Request) -> PlainTextResponse:
    return PlainTextResponse(client_ip(request))


def _client(trusted: list[str], peer: str) -> AsyncClient:
    app = TrustedProxyMiddleware(Starlette(routes=[Route("/", _echo)]), trusted=trusted)
    return AsyncClient(transport=ASGITransport(app=app, client=(peer, 50000)), base_url="http://t")


@pytest.mark.parametrize(
    ("trusted", "peer", "forwarded", "seen"),
    [
        ([], CADDY, "203.0.113.7", CADDY),  # no proxy configured: the header is ignored
        (["172.30.0.10"], CADDY, "203.0.113.7", "203.0.113.7"),  # through Caddy
        (["172.30.0.0/24"], CADDY, "203.0.113.7", "203.0.113.7"),  # a network works too
        (["172.30.0.10"], "198.51.100.9", "203.0.113.7", "198.51.100.9"),  # not from Caddy
        # a visitor's own header is kept by a proxy only in front of the real address
        (["172.30.0.10"], CADDY, "1.2.3.4, 203.0.113.7", "203.0.113.7"),
        (["172.30.0.10"], CADDY, "not-an-ip", CADDY),  # junk: keep the peer
        (["172.30.0.10"], CADDY, None, CADDY),  # no header: keep the peer
        (["172.30.0.10"], CADDY, "2001:db8:1:2:3::9", "2001:db8:1:2::/64"),  # IPv6 -> its /64
    ],
)
async def test_the_visitor_ip_comes_through_a_trusted_proxy_only(trusted, peer, forwarded, seen):
    headers = {"X-Forwarded-For": forwarded} if forwarded else {}
    async with _client(trusted, peer) as client:
        assert (await client.get("/", headers=headers)).text == seen


def test_the_setting_takes_addresses_and_networks_and_refuses_junk(settings):
    s = settings.model_copy(update={})
    parsed = Settings.model_validate(
        s.model_dump() | {"TRUSTED_PROXY_IPS": "172.30.0.10, 10.0.0.0/8"}
    )
    assert parsed.TRUSTED_PROXY_IPS == ["172.30.0.10", "10.0.0.0/8"]
    with pytest.raises(ValidationError, match="TRUSTED_PROXY_IPS"):
        Settings.model_validate(s.model_dump() | {"TRUSTED_PROXY_IPS": "caddy"})


def test_the_app_uses_the_middleware_only_when_a_proxy_is_set(settings):
    from app.main import create_app

    def wrapped(app) -> bool:
        return any(m.cls is TrustedProxyMiddleware for m in app.user_middleware)

    assert not wrapped(create_app(settings))
    assert wrapped(create_app(settings.model_copy(update={"TRUSTED_PROXY_IPS": [CADDY]})))
