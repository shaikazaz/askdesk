"""SPEC I2: security headers on every API response, CSP reports, and no CORS."""

import json
import logging

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.csp import extract_reports, mask_url, safe_directive
from app.core.headers import API_CSP, HSTS
from app.main import create_app

BASE = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
    "cross-origin-opener-policy": "same-origin",
    "x-frame-options": "DENY",
    "content-security-policy": API_CSP,
}


def assert_security_headers(response) -> None:
    for name, value in BASE.items():
        assert response.headers.get(name) == value, name
    assert response.headers["cache-control"] == "no-store"


async def test_ok_response_has_the_headers(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert_security_headers(response)
    assert "strict-transport-security" not in response.headers  # never on localhost/dev


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("GET", "/me", 401),  # not logged in
        ("GET", "/no-such-page", 404),
        ("POST", "/auth/logout", 403),  # CSRF failure answered by the middleware
        ("GET", "/auth/logout", 405),  # wrong method
    ],
)
async def test_error_responses_have_the_headers(client, method, path, status):
    response = await client.request(method, path)
    assert response.status_code == status
    assert_security_headers(response)


async def test_unhandled_exception_500_has_the_headers(app, client):
    from fastapi import APIRouter

    boom = APIRouter()

    @boom.get("/_boom")
    async def _boom() -> None:
        raise RuntimeError("boom")

    app.include_router(boom)
    response = await client.get("/_boom")
    assert response.status_code == 500
    assert_security_headers(response)


async def test_dev_docs_page_has_no_api_csp(client):
    # Swagger UI (development only) loads scripts from a CDN; the API CSP would block it.
    response = await client.get("/docs")
    assert response.status_code == 200
    assert "content-security-policy" not in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_hsts_only_in_production(settings, monkeypatch):
    prod = settings.model_copy(update={"ENV": "production"})
    # create_app refuses fakes in production; the headers don't depend on providers.
    monkeypatch.setattr("app.main.ensure_no_fakes_in_production", lambda _s: None)
    monkeypatch.setattr("app.main.get_llm_chain", lambda *_a: None)
    monkeypatch.setattr("app.main.get_search_rewrite_chain", lambda *_a: None)
    monkeypatch.setattr("app.main.get_embedder", lambda _s: None)
    app = create_app(prod)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        response = await c.get("/health")
        missing = await c.get("/docs")  # docs are off in production: 404 with the full CSP
    await app.state.redis.aclose()
    assert response.headers["strict-transport-security"] == HSTS
    assert_security_headers(response)
    assert missing.status_code == 404
    assert missing.headers["content-security-policy"] == API_CSP


# --- no CORS (SPEC I2) ------------------------------------------------------------------------


async def test_cross_origin_request_gets_no_cors_header(client):
    response = await client.get("/health", headers={"Origin": "https://evil.example"})
    assert response.status_code == 200
    assert not [h for h in response.headers if h.startswith("access-control-")]


async def test_preflight_gets_no_cors_header(client):
    response = await client.options(
        "/me",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "DELETE",
            "Access-Control-Request-Headers": "x-csrf-token",
        },
    )
    assert response.status_code == 405  # no CORS handler answers the preflight
    assert not [h for h in response.headers if h.startswith("access-control-")]


# --- POST /csp-report ------------------------------------------------------------------------

LEGACY = {
    "csp-report": {
        "document-uri": "https://askdesk.example/chat?token=secret-in-url",
        "referrer": "",
        "violated-directive": "script-src-elem",
        "effective-directive": "script-src-elem",
        "original-policy": "default-src 'self'; report-uri /api/csp-report",
        "blocked-uri": "https://evil.example/x.js?session=abc123",
    }
}


async def test_report_is_accepted_without_login_or_csrf(client, redis, caplog):
    caplog.set_level(logging.INFO)
    response = await client.post(
        "/csp-report",
        content=json.dumps(LEGACY),
        headers={"Content-Type": "application/csp-report", "Cookie": "access_token=abc.def"},
    )
    assert response.status_code == 204
    assert_security_headers(response)
    logged = caplog.text
    assert "csp_violation" in logged
    assert "script-src-elem" in logged
    assert "https://evil.example" in logged
    # Masked: no path, query, page URL or cookie reaches the log.
    for secret in ("abc123", "x.js", "secret-in-url", "/chat", "abc.def", "original-policy"):
        assert secret not in logged


async def test_reporting_api_format_is_accepted(client, redis, caplog):
    caplog.set_level(logging.INFO)
    reports = [
        {
            "type": "csp-violation",
            "url": "https://askdesk.example/documents",
            "body": {"effectiveDirective": "style-src-attr", "blockedURL": "inline"},
        }
    ]
    response = await client.post(
        "/csp-report",
        content=json.dumps(reports),
        headers={"Content-Type": "application/reports+json"},
    )
    assert response.status_code == 204
    assert "style-src-attr" in caplog.text


async def test_big_report_is_refused(client, redis):
    body = json.dumps({"csp-report": {"blocked-uri": "x" * 9000}})
    response = await client.post(
        "/csp-report", content=body, headers={"Content-Type": "application/csp-report"}
    )
    assert response.status_code == 413


async def test_big_report_without_content_length_is_refused(client, redis):
    async def chunks():
        for _ in range(10):
            yield b"x" * 1024

    response = await client.post("/csp-report", content=chunks())
    assert response.status_code == 413


async def test_garbage_report_is_204_and_logs_nothing_from_it(client, redis, caplog):
    caplog.set_level(logging.INFO)
    response = await client.post("/csp-report", content=b"\xff\xfe not json <script>")
    assert response.status_code == 204
    assert "csp_report_unreadable" in caplog.text
    assert "<script>" not in caplog.text


async def test_reports_are_rate_limited_per_ip(client, redis, settings):
    for _ in range(settings.CSP_REPORTS_PER_MINUTE):
        assert (await client.post("/csp-report", content=b"{}")).status_code == 204
    response = await client.post("/csp-report", content=b"{}")
    assert response.status_code == 429
    assert response.headers["retry-after"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://evil.example/a.js?t=1#f", "https://evil.example"),
        ("https://user:pw@evil.example:8443/p", "https://evil.example:8443"),
        ("inline", "inline"),
        ("eval", "eval"),
        ("data:image/png;base64,AAAA", "data:"),
        ("chrome-extension://abc/script.js", "chrome-extension:"),
        ("", "none"),
        (None, "none"),
        (42, "none"),
        ("not a url at all", "other"),
    ],
)
def test_blocked_url_is_masked(value, expected):
    assert mask_url(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("script-src-elem", "script-src-elem"),
        ("script-src 'self' https://x", "script-src"),  # the policy text is dropped
        ("<img onerror=1>", "unknown"),
        (None, "unknown"),
        ("a" * 80, "unknown"),
    ],
)
def test_directive_is_cleaned(value, expected):
    assert safe_directive(value) == expected


def test_reporting_api_logs_at_most_five_reports():
    reports = [{"body": {"effectiveDirective": "img-src", "blockedURL": "data:"}}] * 50
    assert len(extract_reports(reports)) == 5
    assert extract_reports({"something": "else"}) == []
    assert extract_reports([1, "x", {"body": "no"}]) == []
