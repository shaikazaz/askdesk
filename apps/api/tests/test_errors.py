import pytest
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.core.errors import AppError
from app.main import create_app


class Item(BaseModel):
    name: str
    count: int


router = APIRouter()


@router.post("/_test/items")
async def make_item(item: Item) -> Item:
    return item


@router.get("/_test/boom")
async def boom() -> None:
    raise RuntimeError("secret internal detail /etc/passwd")


@router.get("/_test/conflict")
async def conflict() -> None:
    raise AppError(409, "invalid_transition", "Cannot publish a failed document.")


@pytest.fixture
async def err_client(settings):
    app = create_app(settings)
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


def assert_error_shape(response, status: int, code: str) -> dict:
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "request_id"}
    assert body["error"]["code"] == code
    assert body["error"]["request_id"] == response.headers["X-Request-ID"]
    return body["error"]


async def test_unknown_route_returns_404_in_our_format(err_client):
    error = assert_error_shape(await err_client.get("/nope"), 404, "not_found")
    assert error["message"] == "Not Found."


async def test_validation_error_returns_422_in_our_format(err_client):
    response = await err_client.post(
        "/_test/items",
        json={"name": "x", "count": "many"},
        headers={"X-CSRF-Token": "t0k", "Cookie": "csrf_token=t0k"},  # pass the CSRF check
    )
    error = assert_error_shape(response, 422, "validation_error")
    assert "count" in error["message"]
    assert "many" not in error["message"]  # the submitted value is never echoed


async def test_crash_returns_500_without_stack_trace(err_client):
    response = await err_client.get("/_test/boom")
    error = assert_error_shape(response, 500, "internal_error")
    text = response.text
    assert "Traceback" not in text
    assert "RuntimeError" not in text
    assert "/etc/passwd" not in text
    assert error["message"] == "Something went wrong. Please try again."


async def test_app_error_uses_its_own_code(err_client):
    error = assert_error_shape(await err_client.get("/_test/conflict"), 409, "invalid_transition")
    assert error["message"] == "Cannot publish a failed document."


async def test_crash_is_logged_with_request_id(settings, capsys):
    import json

    app = create_app(settings)
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        response = await c.get("/_test/boom")
    records = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.strip()]
    crash = [r for r in records if r.get("event") == "unhandled_exception"]
    assert crash and crash[0]["request_id"] == response.headers["X-Request-ID"]
    assert "RuntimeError" in crash[0]["exception"]  # the trace stays in the server log


async def test_a_closed_tab_is_logged_as_info_not_as_a_crash(settings, capsys):
    # 9G G-AN2: every closed tab mid-answer logged "unhandled_exception" (an error for Sentry)
    import json

    from starlette.requests import ClientDisconnect

    from app.core.request_context import RequestContextMiddleware

    async def streams_then_loses_the_client(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise ClientDisconnect()

    create_app(settings)  # configures the JSON logging
    capsys.readouterr()
    middleware = RequestContextMiddleware(streams_then_loses_the_client)
    scope = {"type": "http", "method": "POST", "path": "/ask", "headers": []}

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        return None

    await middleware(scope, receive, send)  # no exception for the server
    records = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.strip()]
    events = [r.get("event") for r in records]
    assert "unhandled_exception" not in events
    assert "client_disconnected" in events
