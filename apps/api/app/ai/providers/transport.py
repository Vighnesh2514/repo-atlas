"""Bounded standard-library HTTP transport for provider adapters.

Security properties:
- no environment proxies;
- no redirect following (even to the same host);
- explicit timeout;
- system-default TLS verification;
- http(s) only, credentials-in-URL rejected;
- response body read with a hard byte cap;
- aggregate response headers capped;
- JSON content type required for successful responses.

The transport never logs requests, headers, bodies or API keys.
"""

from __future__ import annotations

import json
import http.client
import socket
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Mapping, Protocol
from urllib.parse import urlparse

DEFAULT_TIMEOUT_SECONDS = 30
DEFAULT_MAX_RESPONSE_BYTES = 1_048_576
DEFAULT_MAX_RESPONSE_HEADER_BYTES = 65_536


class TransportError(Exception):
    """A bounded transport failure with a fixed, non-sensitive message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes
    content_type: str | None


class Transport(Protocol):
    def post_json(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, object],
        *,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> HttpResponse: ...


class _RedirectRejected(Exception):
    pass


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise _RedirectRejected()


def _validate_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise TransportError("invalid_url", "The provider URL is not a valid HTTP(S) URL.")
    if parsed.username or parsed.password:
        raise TransportError("invalid_url", "Provider URLs may not contain credentials.")
    if parsed.query or parsed.fragment:
        raise TransportError("invalid_url", "Provider URLs may not contain a query or fragment.")


def _validate_headers(headers: Mapping[str, str]) -> None:
    for name, value in headers.items():
        if not name or any(char in name for char in "\r\n:"):
            raise TransportError("invalid_headers", "A provider header name is invalid.")
        if any(char in value for char in "\r\n"):
            raise TransportError("invalid_headers", "A provider header value is invalid.")


def _content_type(value: str | None) -> str | None:
    if not value:
        return None
    return value.split(";", 1)[0].strip().lower() or None


def _header_bytes(headers: Mapping[str, str]) -> int:
    return sum(
        len(str(name)) + len(str(value)) + 4
        for name, value in headers.items()
    )


class UrllibTransport:
    """Single-request transport using ``urllib.request`` with hardened defaults."""

    def __init__(
        self,
        *,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        max_response_header_bytes: int = DEFAULT_MAX_RESPONSE_HEADER_BYTES,
        tls_context: ssl.SSLContext | None = None,
    ) -> None:
        self.max_response_bytes = max_response_bytes
        if (
            not isinstance(max_response_bytes, int)
            or isinstance(max_response_bytes, bool)
            or max_response_bytes < 1
        ):
            raise ValueError("max_response_bytes must be a positive integer.")
        self.max_response_header_bytes = max_response_header_bytes
        if (
            not isinstance(max_response_header_bytes, int)
            or isinstance(max_response_header_bytes, bool)
            or max_response_header_bytes < 1
        ):
            raise ValueError(
                "max_response_header_bytes must be a positive integer."
            )
        self.tls_context = tls_context or ssl.create_default_context()
        if (
            self.tls_context.verify_mode != ssl.CERT_REQUIRED
            or not self.tls_context.check_hostname
        ):
            raise ValueError("TLS certificate verification may not be disabled.")
        # Explicit empty ProxyHandler prevents urllib from adding an
        # environment-derived proxy handler. The redirect handler refuses all
        # 3xx responses rather than following them.
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirectHandler(),
            urllib.request.HTTPSHandler(context=self.tls_context),
            urllib.request.HTTPHandler(),
        )

    def post_json(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, object],
        *,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> HttpResponse:
        _validate_url(url)
        _validate_headers(headers)

        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        request_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            **dict(headers),
        }
        request = urllib.request.Request(
            url,
            data=body,
            headers=request_headers,
            method="POST",
        )

        try:
            with self.opener.open(request, timeout=timeout_seconds) as response:
                raw = response.read(self.max_response_bytes + 1)
                if len(raw) > self.max_response_bytes:
                    raise TransportError(
                        "response_too_large",
                        "The provider response exceeded the safe size limit.",
                    )
                headers = dict(response.headers.items())
                if _header_bytes(headers) > self.max_response_header_bytes:
                    raise TransportError(
                        "response_headers_too_large",
                        "The provider response headers exceeded the safe size limit.",
                    )
                content_type = _content_type(response.headers.get("Content-Type"))
                if not 200 <= int(response.status) < 300:
                    return HttpResponse(
                        status=int(response.status),
                        headers=headers,
                        body=raw,
                        content_type=content_type,
                    )
                if content_type != "application/json":
                    raise TransportError(
                        "invalid_content_type",
                        "The provider returned an unsupported content type.",
                    )
                return HttpResponse(
                    status=int(response.status),
                    headers=headers,
                    body=raw,
                    content_type=content_type,
                )
        except _RedirectRejected:
            raise TransportError(
                "redirect_rejected", "The provider attempted a redirect, which is disabled."
            ) from None
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read(self.max_response_bytes + 1)
            except (socket.timeout, TimeoutError):
                raise TransportError("timeout", "The provider request timed out.") from None
            except http.client.HTTPException:
                raise TransportError(
                    "invalid_response", "The provider response was malformed."
                ) from None
            except OSError:
                raise TransportError(
                    "network_error", "The provider response could not be read."
                ) from None
            if len(raw) > self.max_response_bytes:
                raise TransportError(
                    "response_too_large",
                    "The provider response exceeded the safe size limit.",
                ) from None
            headers = dict(exc.headers.items()) if exc.headers else {}
            if _header_bytes(headers) > self.max_response_header_bytes:
                raise TransportError(
                    "response_headers_too_large",
                    "The provider response headers exceeded the safe size limit.",
                ) from None
            return HttpResponse(
                status=int(exc.code),
                headers=headers,
                body=raw,
                content_type=_content_type(exc.headers.get("Content-Type") if exc.headers else None),
            )
        except (socket.timeout, TimeoutError):
            raise TransportError("timeout", "The provider request timed out.") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise TransportError("timeout", "The provider request timed out.") from None
            raise TransportError(
                "network_error", "The provider could not be reached."
            ) from None
        except http.client.HTTPException:
            raise TransportError(
                "invalid_response", "The provider response was malformed."
            ) from None
        except OSError:
            raise TransportError(
                "network_error", "The provider could not be reached."
            ) from None
