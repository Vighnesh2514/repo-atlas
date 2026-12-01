"""Structured logging.

Two formats are supported:

* JSON (default) — one object per line, suitable for log files and tooling.
* Text (development) — human-readable, with extra fields appended as ``key=value``.

Uvicorn's own loggers are re-pointed at the root handler so the process emits a
single, consistent format.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

from .config import Settings

# Attributes that every LogRecord carries; everything else came from `extra`.
_STANDARD_ATTRS = set(
    vars(logging.LogRecord(name="", level=0, pathname="", lineno=0, msg="", args=(), exc_info=None))
)

_TEXT_FORMAT = "%(asctime)s %(levelname)-8s %(name)s %(message)s"
_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"


class JsonFormatter(logging.Formatter):
    """Renders a log record as a single JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, _DATE_FORMAT),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key in _STANDARD_ATTRS or key in payload or key.startswith("_"):
                continue
            if key == "color_message":  # uvicorn-specific ANSI duplicate
                continue
            payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """Human-readable formatter that keeps ``extra`` fields visible."""

    def __init__(self) -> None:
        super().__init__(_TEXT_FORMAT, datefmt=_DATE_FORMAT)

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        extras = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _STANDARD_ATTRS and not key.startswith("_")
        }
        if not extras:
            return base
        suffix = " ".join(f"{key}={value}" for key, value in extras.items())
        return f"{base} {suffix}"


class SanitizedServerExceptionFilter(logging.Filter):
    """Sanitize only Uvicorn's uncaught ASGI request-exception event."""

    def filter(self, record: logging.LogRecord) -> bool:
        if (
            record.name == "uvicorn.error"
            and record.getMessage() == "Exception in ASGI application\n"
            and record.exc_info
        ):
            error_type = type(record.exc_info[1]).__name__
            record.msg = "asgi_exception_sanitized"
            record.args = ()
            record.exc_info = None
            record.exc_text = None
            record.error_type = error_type
        return True


def configure_logging(settings: Settings) -> None:
    """Install a single root handler and route uvicorn through it."""
    level = getattr(logging, settings.log_level, logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if settings.log_json else TextFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    # Uvicorn's protocol layer logs uncaught request exceptions using this
    # exact event. Keep unrelated server/framework exception diagnostics intact.
    server_error_filter = SanitizedServerExceptionFilter()
    server_logger = logging.getLogger("uvicorn.error")
    server_logger.filters = [
        existing for existing in server_logger.filters
        if not isinstance(existing, SanitizedServerExceptionFilter)
    ]
    server_logger.addFilter(server_error_filter)
    # RequestContextMiddleware records safe metadata without query strings.
    # Uvicorn's access logger includes the raw URL/query, so disable it to avoid
    # accidentally persisting search terms or other sensitive query values.
    logging.getLogger("uvicorn.access").disabled = True

    # Third-party HTTP chatter is noisy at DEBUG and never useful at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
