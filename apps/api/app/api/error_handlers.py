"""Uniform JSON error envelopes.

Every failure leaves the process as::

    {"error": {"code": "...", "message": "...", "details": {...}}}

Unexpected exceptions are logged by type without their messages or tracebacks,
and answered with a generic message, so request and provider data stay out of
application logs and client responses.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import AppError

logger = logging.getLogger(__name__)

_ERROR_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
_API_ERROR_CSP = (
    "default-src 'none'; object-src 'none'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)


def _envelope(
    code: str,
    message: str,
    *,
    details: dict[str, object] | None = None,
) -> dict[str, object]:
    error: dict[str, object] = {"code": code, "message": message}
    if details:
        error["details"] = details
    return {"error": error}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        logger.warning(
            "app_error",
            extra={
                "event": "app_error",
                "code": exc.code,
                "status_code": exc.status_code,
                "path": request.url.path,
            },
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(exc.code, exc.message, details=exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = {
            "errors": [
                {"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]}
                for error in exc.errors()
            ]
        }
        return JSONResponse(
            status_code=422,
            content=_envelope("validation_error", "Request validation failed.", details=details),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "Request failed."
        response = JSONResponse(
            status_code=exc.status_code,
            content=_envelope(f"http_{exc.status_code}", message),
        )
        if exc.headers:
            for header, value in exc.headers.items():
                response.headers[header] = value
        return response

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # Exception strings and tracebacks can carry request/provider data.
        # Keep only a safe type and correlation context in production logs.
        logger.error(
            "unhandled_error",
            extra={
                "event": "unhandled_error",
                "path": request.url.path,
                "error_type": type(exc).__name__,
            },
        )
        headers = dict(_ERROR_SECURITY_HEADERS)
        if request.url.path.startswith("/api/v1/"):
            headers["Content-Security-Policy"] = _API_ERROR_CSP
        request_id = getattr(request.state, "request_id", None)
        if request_id:
            headers["X-Request-ID"] = request_id
        return JSONResponse(
            status_code=500,
            content=_envelope("internal_error", "Internal server error."),
            headers=headers,
        )
