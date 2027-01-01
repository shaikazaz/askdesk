"""structlog setup: every log line is one JSON object that carries the request_id.

Standard-library loggers (uvicorn, sqlalchemy, celery) are routed through the same
JSON renderer, so the whole process writes one format.
"""

import logging
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog

# Never logged in clear (SPEC A10-A12, I4): if a log call ever passes one of these keys,
# its value is replaced. Our code doesn't log them; this is a safety net.
SENSITIVE_KEYS = frozenset(
    {
        "password",
        "current_password",
        "new_password",
        "code",
        "backup_code",
        "backup_codes",
        "secret",
        "totp_secret",
        "otpauth_uri",
        "device_id",
        "token",
        "access_token",
        "refresh_token",
        "twofa_pending",
    }
)
MASK = "[masked]"


def mask_personal_data(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """Phone numbers and email addresses inside any logged text are masked like the B7
    warning ("98******10", "a***@student.example.edu"), SPEC I4. Roll numbers are per workspace
    and can't be known here; the code never logs questions (only counts and ids)."""
    from app.services.rag.preprocessing import (
        pii,  # here, not at the top: pii itself imports this module
    )

    for key, value in event_dict.items():
        if isinstance(value, str) and ("@" in value or any(c.isdigit() for c in value)):
            event_dict[key] = pii.mask_personal_data(value)
    return event_dict


def mask_sensitive(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for key in event_dict.keys() & SENSITIVE_KEYS:
        event_dict[key] = MASK
    return event_dict


_SHARED_PROCESSORS: list[structlog.types.Processor] = [
    structlog.contextvars.merge_contextvars,  # adds request_id bound by the middleware
    mask_sensitive,
    mask_personal_data,
    structlog.stdlib.add_log_level,
    structlog.stdlib.add_logger_name,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
]


def configure_logging(level: str = "INFO") -> None:
    structlog.configure(
        processors=[
            *_SHARED_PROCESSORS,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=_SHARED_PROCESSORS,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.format_exc_info,
            # Again AFTER format_exc_info (9C P5): tracebacks and SQL errors are text only
            # from here on, and may quote a question or an email.
            mask_personal_data,
            structlog.processors.JSONRenderer(),
        ],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())

    # Let uvicorn's loggers flow to the root JSON handler; we write our own access log.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").handlers = []
    logging.getLogger("uvicorn.access").propagate = False


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.stdlib.get_logger(name)
