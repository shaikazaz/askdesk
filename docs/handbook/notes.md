# AskDesk Handbook Notes

## P2.1 API skeleton (app factory, settings, JSON logs, request IDs, error format, /health)
**Why:** Every later feature needs one place to read config, one log format and one error shape.
**How it works:**
- `create_app()` builds the FastAPI app. It loads `Settings` first; if a required value (DATABASE_URL, REDIS_URL, JWT_SECRET) is missing, pydantic raises and the app does not start. `hide_input_in_errors` keeps a bad secret out of the error text.
- `RequestContextMiddleware` (pure ASGI, safe for streaming) picks a request_id, binds it to structlog, adds the `X-Request-ID` header, writes one access-log line, and turns any crash into a clean 500.
- Error handlers turn 404/405/422/HTTP errors and our own `AppError` into `{"error":{"code","message","request_id"}}`. The 422 message names the field but never echoes the input.
- structlog renders JSON; uvicorn's own logs go through the same renderer.
**Files:** `apps/api/app/main.py` (`create_app`), `app/core/config.py` (`Settings`, `get_settings`), `app/core/logging.py` (`configure_logging`), `app/core/request_context.py` (`RequestContextMiddleware`), `app/core/errors.py` (`AppError`, `register_error_handlers`), `app/api/health.py`.
**Tests:** `tests/test_health.py`, `tests/test_errors.py`, `tests/test_settings.py` (missing values, short secret not echoed, bad provider names, bad ENV).
**Interview Qs:**
1. *Why a pure ASGI middleware instead of `@app.middleware("http")`?* The decorator style (BaseHTTPMiddleware) wraps the response body and has known problems with streaming and context variables. Pure ASGI just wraps `send`, so it works with SSE later.
2. *Why catch 500s in the middleware, not in an exception handler?* Starlette runs the `Exception` handler in the outermost middleware, outside ours, so the response would miss the `X-Request-ID` header. Catching inside our middleware keeps the header and the log line together.
