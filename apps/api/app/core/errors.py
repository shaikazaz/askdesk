"""One error format for every failure: {"error": {"code", "message", "request_id"}}.

Stack traces are logged on the server, never sent to the client.
"""

from http import HTTPStatus

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
}

INTERNAL_ERROR_MESSAGE = "Something went wrong. Please try again."


class AppError(Exception):
    """Raise this from app code to return a clean error with our own code and message."""

    def __init__(
        self, status_code: int, code: str, message: str, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers


def current_request_id(request: Request | None = None) -> str:
    if request is not None:
        rid = getattr(request.state, "request_id", None)
        if rid:
            return rid
    return str(structlog.contextvars.get_contextvars().get("request_id", ""))


def error_body(code: str, message: str, request_id: str) -> dict:
    return {"error": {"code": code, "message": message, "request_id": request_id}}


def error_response(
    status_code: int, code: str, message: str, request_id: str, headers: dict | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=error_body(code, message, request_id),
        headers=headers,
    )


def _phrase(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return "Request failed"


def _default_message(status_code: int) -> str:
    return _phrase(status_code) + "."


async def _app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return error_response(
        exc.status_code, exc.code, exc.message, current_request_id(request), headers=exc.headers
    )


async def _http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    status_code = exc.status_code
    code = _CODES.get(status_code, "error" if status_code < 500 else "internal_error")
    if status_code >= 500:
        message = INTERNAL_ERROR_MESSAGE
    elif isinstance(exc.detail, str) and exc.detail not in ("", _phrase(status_code)):
        message = exc.detail
    else:
        message = _default_message(status_code)
    return error_response(
        status_code, code, message, current_request_id(request), headers=exc.headers
    )


async def _validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Describe the first problem only; never echo the submitted input back.
    errors = exc.errors()
    if errors:
        first = errors[0]
        where = ".".join(str(part) for part in first.get("loc", ()))
        message = f"{where}: {first.get('msg', 'invalid value')}" if where else first.get("msg")
    else:
        message = "Invalid request."
    return error_response(422, "validation_error", str(message), current_request_id(request))


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_error_handler)  # type: ignore[arg-type]
    # Unexpected exceptions (500) are caught in RequestContextMiddleware, which logs the
    # stack trace and returns the same error format with the X-Request-ID header.
