import json
import re

from app.main import create_app


async def test_health_returns_ok(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_every_response_has_a_request_id_header(client):
    response = await client.get("/health")
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])


async def test_safe_incoming_request_id_is_kept(client):
    response = await client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert response.headers["X-Request-ID"] == "abc-123"


async def test_unsafe_incoming_request_id_is_replaced(client):
    response = await client.get("/health", headers={"X-Request-ID": 'bad id"<script>'})
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])


async def test_health_rejects_post(client):
    # With a valid CSRF pair, so the request reaches routing (the CSRF check runs first).
    response = await client.post(
        "/health", headers={"X-CSRF-Token": "t0k", "Cookie": "csrf_token=t0k"}
    )
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"


async def test_log_lines_are_json_with_request_id(settings, capsys):
    from httpx import ASGITransport, AsyncClient

    app = create_app(settings)  # configures logging onto the captured stdout
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        response = await c.get("/health")
    request_id = response.headers["X-Request-ID"]

    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    records = [json.loads(line) for line in lines]  # fails if any line is not JSON
    access = [r for r in records if r.get("event") == "request"]
    assert access, "expected an access-log line"
    assert access[0]["request_id"] == request_id
    assert access[0]["status"] == 200
    assert access[0]["path"] == "/health"


async def test_health_says_when_the_process_runs_old_code(settings, tmp_path):
    import os

    from httpx import ASGITransport, AsyncClient

    from app.core.code_version import CodeCheck

    module = tmp_path / "a.py"
    module.write_text("x = 1\n", encoding="utf-8")
    app = create_app(settings)
    assert app.state.code_check is None  # only in development
    app.state.code_check = CodeCheck(tmp_path)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/health")).json() == {"status": "ok"}
        later = module.stat().st_mtime + 5
        os.utime(module, (later, later))
        response = await c.get("/health")
    assert (response.status_code, response.json()) == (503, {"status": "old_code"})
