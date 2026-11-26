"""Phase 5.3 Stage 2 secure transport tests.

All HTTP tests use a loopback-only server. No external network is contacted.
"""

from __future__ import annotations

import json
import http.client
import ssl
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.ai.providers.transport import TransportError, UrllibTransport


class _Handler(BaseHTTPRequestHandler):
    hits: dict[str, int] = {}

    def log_message(self, format, *args):  # noqa: ANN001
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        _Handler.hits[self.path] = _Handler.hits.get(self.path, 0) + 1

        if self.path.startswith("/redirect"):
            try:
                code = int(self.path.rsplit("-", 1)[-1])
            except ValueError:
                code = 302
            if "cross" in self.path:
                location = f"http://localhost:{self.server.server_address[1]}/target"
            else:
                location = "/target"
            self.send_response(code)
            self.send_header("Location", location)
            self.end_headers()
            return
        if self.path == "/target":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            body = json.dumps({"ok": True}).encode()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/text":
            body = b"not json"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/large":
            body = b"x" * 200
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/unauthorized":
            body = b"provider body with sk-secret"
            self.send_response(401)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/unauthorized-large":
            body = b"x" * 200
            self.send_response(401)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/large-headers":
            body = b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for index in range(20):
                self.send_header(f"X-Test-{index}", "v" * 100)
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/slow":
            time.sleep(0.25)
            body = b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/ok":
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()


@pytest.fixture
def http_server():
    _Handler.hits = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_successful_json_response(http_server: str) -> None:
    transport = UrllibTransport()
    response = transport.post_json(
        f"{http_server}/ok", {}, {"hello": "world"}, timeout_seconds=5
    )

    assert response.status == 200
    assert response.content_type == "application/json"
    assert response.body == b'{"ok": true}'


def test_redirects_are_rejected_and_not_followed(http_server: str) -> None:
    transport = UrllibTransport()

    with pytest.raises(TransportError) as caught:
        transport.post_json(
            f"{http_server}/redirect-302", {}, {"hello": "world"}, timeout_seconds=5
        )

    assert caught.value.code == "redirect_rejected"
    assert _Handler.hits.get("/target", 0) == 0


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_all_redirect_statuses_are_rejected(http_server: str, code: int) -> None:
    transport = UrllibTransport()

    with pytest.raises(TransportError) as caught:
        transport.post_json(
            f"{http_server}/redirect-{code}", {}, {"hello": "world"}, timeout_seconds=5
        )

    assert caught.value.code == "redirect_rejected"
    assert _Handler.hits.get("/target", 0) == 0


def test_cross_host_redirect_is_rejected(http_server: str) -> None:
    transport = UrllibTransport()

    with pytest.raises(TransportError) as caught:
        transport.post_json(
            f"{http_server}/redirect-cross-307",
            {},
            {"hello": "world"},
            timeout_seconds=5,
        )

    assert caught.value.code == "redirect_rejected"
    assert _Handler.hits.get("/target", 0) == 0


def test_invalid_content_type_is_rejected(http_server: str) -> None:
    transport = UrllibTransport()

    with pytest.raises(TransportError) as caught:
        transport.post_json(
            f"{http_server}/text", {}, {"hello": "world"}, timeout_seconds=5
        )

    assert caught.value.code == "invalid_content_type"


def test_oversized_response_is_rejected(http_server: str) -> None:
    transport = UrllibTransport(max_response_bytes=64)

    with pytest.raises(TransportError) as caught:
        transport.post_json(
            f"{http_server}/large", {}, {"hello": "world"}, timeout_seconds=5
        )

    assert caught.value.code == "response_too_large"


def test_oversized_http_error_body_is_rejected(http_server: str) -> None:
    transport = UrllibTransport(max_response_bytes=64)

    with pytest.raises(TransportError) as caught:
        transport.post_json(
            f"{http_server}/unauthorized-large",
            {},
            {"hello": "world"},
            timeout_seconds=5,
        )

    assert caught.value.code == "response_too_large"
    assert "x" * 100 not in str(caught.value)


def test_oversized_response_headers_are_rejected(http_server: str) -> None:
    transport = UrllibTransport(max_response_header_bytes=256)

    with pytest.raises(TransportError) as caught:
        transport.post_json(
            f"{http_server}/large-headers",
            {},
            {"hello": "world"},
            timeout_seconds=5,
        )

    assert caught.value.code == "response_headers_too_large"
    assert "v" * 100 not in str(caught.value)


def test_http_framing_exceptions_are_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    exceptions = [
        http.client.IncompleteRead(b"partial-secret-response", 10),
        http.client.BadStatusLine("malformed status"),
        http.client.HTTPException("framing error"),
    ]
    for exception in exceptions:
        transport = UrllibTransport()

        def boom(*args, **kwargs):
            raise exception

        monkeypatch.setattr(transport.opener, "open", boom)
        with pytest.raises(TransportError) as caught:
            transport.post_json(
                "https://example.invalid/v1",
                {},
                {"hello": "world"},
                timeout_seconds=5,
            )

        assert caught.value.code == "invalid_response"
        assert "partial-secret-response" not in str(caught.value)


def test_http_error_body_read_exception_is_normalized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BadBody:
        def read(self, amount: int = -1) -> bytes:
            raise http.client.IncompleteRead(b"partial-secret-response", 10)

        def close(self) -> None:
            return None

    transport = UrllibTransport()
    error = urllib.error.HTTPError(
        "https://example.invalid/v1", 500, "provider error", {}, BadBody()
    )

    def boom(*args, **kwargs):
        raise error

    monkeypatch.setattr(transport.opener, "open", boom)
    with pytest.raises(TransportError) as caught:
        transport.post_json(
            "https://example.invalid/v1",
            {},
            {"hello": "world"},
            timeout_seconds=5,
        )

    assert caught.value.code == "invalid_response"
    assert "partial-secret-response" not in str(caught.value)


def test_max_response_bytes_must_be_positive() -> None:
    for value in (0, -1, True, "64"):
        with pytest.raises(ValueError):
            UrllibTransport(max_response_bytes=value)  # type: ignore[arg-type]

    for value in (0, -1, True, "64"):
        with pytest.raises(ValueError):
            UrllibTransport(
                max_response_header_bytes=value  # type: ignore[arg-type]
            )


def test_non_success_status_is_returned_without_content_type_check(
    http_server: str,
) -> None:
    transport = UrllibTransport()

    response = transport.post_json(
        f"{http_server}/unauthorized", {}, {"hello": "world"}, timeout_seconds=5
    )

    assert response.status == 401
    assert b"sk-secret" in response.body


def test_timeout_is_normalized(http_server: str) -> None:
    transport = UrllibTransport()

    with pytest.raises(TransportError) as caught:
        transport.post_json(
            f"{http_server}/slow", {}, {"hello": "world"}, timeout_seconds=0.05
        )

    assert caught.value.code == "timeout"


def test_invalid_schemes_and_credentials_are_rejected() -> None:
    transport = UrllibTransport()

    with pytest.raises(TransportError) as scheme:
        transport.post_json("ftp://example.invalid/v1", {}, {}, timeout_seconds=1)
    assert scheme.value.code == "invalid_url"

    with pytest.raises(TransportError) as credentials:
        transport.post_json(
            "https://user:pass@example.invalid/v1", {}, {}, timeout_seconds=1
        )
    assert credentials.value.code == "invalid_url"


def test_header_injection_is_rejected() -> None:
    transport = UrllibTransport()

    with pytest.raises(TransportError) as caught:
        transport.post_json(
            "https://example.invalid/v1",
            {"Authorization": "Bearer safe\r\nInjected: value"},
            {},
            timeout_seconds=1,
        )

    assert caught.value.code == "invalid_headers"


def test_proxy_environment_is_ignored(
    monkeypatch: pytest.MonkeyPatch, http_server: str
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    transport = UrllibTransport()

    proxy_handlers = [
        handler
        for handler in transport.opener.handlers
        if isinstance(handler, urllib.request.ProxyHandler)
    ]

    # build_opener omits an empty ProxyHandler; either way no environment
    # proxy is used for the request.
    assert proxy_handlers == []
    response = transport.post_json(
        f"{http_server}/ok", {}, {"hello": "world"}, timeout_seconds=5
    )
    assert response.status == 200


def test_tls_verification_is_enabled() -> None:
    transport = UrllibTransport()

    assert transport.tls_context.verify_mode == ssl.CERT_REQUIRED
    assert transport.tls_context.check_hostname is True


def test_insecure_tls_context_is_rejected() -> None:
    insecure = ssl.create_default_context()
    insecure.check_hostname = False
    insecure.verify_mode = ssl.CERT_NONE

    with pytest.raises(ValueError):
        UrllibTransport(tls_context=insecure)
