"""Request-scoped middleware: correlation id, access log, security headers."""

from __future__ import annotations

import ipaddress
import logging
import os
import time
import uuid
from urllib.parse import urlsplit

from starlette._utils import parse_host_header
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse

logger = logging.getLogger("repo_atlas.access")

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
_API_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; object-src 'none'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
MAX_API_REQUEST_BODY_BYTES = 1_048_576
# Coverage reports are text documents; allow a larger bounded body only on the
# explicit preview/import routes. All other API bodies keep the 1 MiB cap.
MAX_COVERAGE_REQUEST_BODY_BYTES = 6_000_000


def _origin_key(value: str) -> tuple[str, str, int] | None:
    """Return a normalized HTTP origin key, rejecting URL-like values."""
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        if (
            parsed.scheme not in {"http", "https"}
            or hostname is None
            or not parsed.netloc
            or parsed.netloc.endswith(":")
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path != ""
            or parsed.query
            or parsed.fragment
        ):
            return None
        if hostname.casefold() != "localhost" and not ipaddress.ip_address(hostname).is_loopback:
            return None
        port = parsed.port
        if port is None:
            port = 443 if parsed.scheme == "https" else 80
        if not 1 <= port <= 65535:
            return None
        return parsed.scheme, hostname.casefold(), port
    except (ValueError, UnicodeError):
        return None


class OriginValidationMiddleware:
    """Reject cross-site browser mutations while allowing local UI origins.

    Only configured local frontend origins are trusted. Missing Origin remains
    supported for command-line and same-machine API clients; this is not auth.
    """

    _STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

    DEFAULT_ALLOWED_ORIGINS = (
        "http://127.0.0.1:3000",
        "http://localhost:3000",
        "http://[::1]:3000",
    )

    def __init__(self, app, allowed_origins: tuple[str, ...] | None = None):
        self.app = app
        configured = allowed_origins
        if configured is None:
            raw = os.getenv("REPO_ATLAS_ALLOWED_ORIGINS")
            configured = tuple(
                item.strip() for item in raw.split(",") if item.strip()
            ) if raw else self.DEFAULT_ALLOWED_ORIGINS
        self.allowed_origins = {
            key for origin in configured if (key := _origin_key(origin)) is not None
        }

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"].upper() in self._STATE_CHANGING_METHODS:
            origins = [value for key, value in scope.get("headers", []) if key.lower() == b"origin"]
            if origins:
                value = ""
                if len(origins) == 1:
                    try:
                        value = origins[0].decode("ascii")
                    except UnicodeDecodeError:
                        pass
                origin_key = _origin_key(value)
                if len(origins) != 1 or origin_key not in self.allowed_origins:
                    response = JSONResponse(
                        {
                            "error": {
                                "code": "untrusted_origin",
                                "message": "State-changing requests must originate from a configured local frontend origin.",
                            }
                        },
                        status_code=403,
                    )
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)


class StrictTrustedHostMiddleware(TrustedHostMiddleware):
    """Apply Starlette's host allowlist and reject invalid or duplicate ports."""

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in {"http", "websocket"}:
            hosts = [value for key, value in scope.get("headers", []) if key.lower() == b"host"]
            parsed = None
            if len(hosts) == 1:
                try:
                    parsed = parse_host_header(hosts[0].decode("ascii"))
                except UnicodeDecodeError:
                    parsed = None
            port = parsed.port if parsed is not None else None
            if (
                parsed is None
                or (
                    port is not None
                    and (
                        not port.isascii()
                        or not port.isdecimal()
                        or len(port) > 5
                        or not 1 <= int(port) <= 65535
                    )
                )
            ):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    response = JSONResponse({"detail": "Invalid host header."}, status_code=400)
                    await response(scope, receive, send)
                return
        await super().__call__(scope, receive, send)


class RequestBodyLimitMiddleware:
    """Preflight bounded API bodies before routing, including unread bodies."""

    def __init__(self, app, max_bytes: int = MAX_API_REQUEST_BODY_BYTES):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        limit = self.max_bytes
        if self.max_bytes == MAX_API_REQUEST_BODY_BYTES and path.endswith(
            ("/coverage/import", "/coverage/preview")
        ):
            limit = MAX_COVERAGE_REQUEST_BODY_BYTES

        content_lengths = [
            value for key, value in scope.get("headers", [])
            if key.lower() == b"content-length"
        ]
        if len(content_lengths) > 1:
            await self._bad_request(scope, receive, send)
            return
        declared_length: int | None = None
        if content_lengths:
            try:
                declared = content_lengths[0].decode("ascii")
            except UnicodeDecodeError:
                await self._bad_request(scope, receive, send)
                return
            if not declared or not declared.isascii() or not declared.isdecimal():
                await self._bad_request(scope, receive, send)
                return
            normalized_length = declared.lstrip("0") or "0"
            if (
                len(normalized_length) > len(str(limit))
                or int(normalized_length) > limit
            ):
                await self._too_large(scope, receive, send, limit)
                return
            declared_length = int(normalized_length)

        # Consume at most the configured limit before dispatch. This ensures a
        # route that ignores its body cannot bypass the cap. Coalesce fragments
        # immediately: retaining individual ASGI messages would amplify memory
        # use for highly fragmented requests.
        body_buffer = bytearray()
        received_bytes = 0
        while True:
            try:
                message = await receive()
            except Exception:
                # A receive failure means the peer or server transport is gone;
                # do not try to write a response to a disconnected client.
                return
            if not isinstance(message, dict):
                await self._bad_request(scope, receive, send)
                return
            message_type = message.get("type")
            if message_type == "http.disconnect":
                return
            if message_type != "http.request":
                await self._bad_request(scope, receive, send)
                return
            body = message.get("body", b"")
            if not isinstance(body, bytes):
                await self._bad_request(scope, receive, send)
                return
            more_body = message.get("more_body", False)
            if not isinstance(more_body, bool):
                await self._bad_request(scope, receive, send)
                return
            received_bytes += len(body)
            if received_bytes > limit:
                await self._too_large(scope, receive, send, limit)
                return
            body_buffer.extend(body)
            if not more_body:
                break

        if declared_length is not None and received_bytes != declared_length:
            await self._bad_request(scope, receive, send)
            return

        # A single replay message preserves the byte stream while avoiding
        # per-fragment object retention. Peak body storage is bounded by the
        # bytearray plus one <= max_bytes immutable copy; drop the mutable copy
        # before dispatch so handlers retain only the replay bytes.
        buffered_body = bytes(body_buffer)
        del body_buffer
        replayed = False

        async def buffered_receive():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": buffered_body, "more_body": False}
            return await receive()

        await self.app(scope, buffered_receive, send)

    async def _bad_request(self, scope, receive, send):
        response = JSONResponse(
            {"error": {"code": "invalid_request_body", "message": "Invalid request body."}},
            status_code=400,
        )
        await response(scope, receive, send)

    async def _too_large(self, scope, receive, send, limit: int):
        response = JSONResponse(
            {
                "error": {
                    "code": "request_too_large",
                    "message": f"Request body exceeds the {limit}-byte limit.",
                }
            },
            status_code=413,
        )
        await response(scope, receive, send)


class RequestContextMiddleware:
    """Adds a request id, emits one structured access log, sets safe headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_request_id = next(
            (value for key, value in scope.get("headers", []) if key.lower() == b"x-request-id"),
            b"",
        )
        request_id = (
            raw_request_id.decode("ascii")
            if 0 < len(raw_request_id) <= 128 and all(33 <= byte <= 126 for byte in raw_request_id)
            else uuid.uuid4().hex[:12]
        )
        scope.setdefault("state", {})["request_id"] = request_id
        method = scope["method"]
        path = scope.get("path", "")
        started = time.perf_counter()
        response_status: int | None = None

        async def send_with_security_headers(message) -> None:
            nonlocal response_status
            if message["type"] == "http.response.start":
                response_status = message["status"]
                headers = list(message.get("headers", []))
                present = {key.lower() for key, _ in headers}
                for header, value in _SECURITY_HEADERS.items():
                    encoded = header.lower().encode("ascii")
                    if encoded not in present:
                        headers.append((encoded, value.encode("ascii")))
                if path.startswith("/api/v1/") and b"content-security-policy" not in present:
                    headers.append((b"content-security-policy", _API_CONTENT_SECURITY_POLICY.encode("ascii")))
                if b"x-request-id" not in present:
                    headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_security_headers)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            # Exception messages and tracebacks can contain user or provider
            # data. Keep a correlation id and type for diagnosis, not payload.
            logger.error(
                "request_failed",
                extra={
                    "event": "request_failed",
                    "request_id": request_id,
                    "method": method,
                    "path": path,
                    "duration_ms": duration_ms,
                    "error_type": type(exc).__name__,
                    "response_started": response_status is not None,
                },
            )
            raise

        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.info(
            "request_completed",
            extra={
                "event": "request_completed",
                "request_id": request_id,
                "method": method,
                "path": path,
                "status_code": response_status,
                "duration_ms": duration_ms,
            },
        )
