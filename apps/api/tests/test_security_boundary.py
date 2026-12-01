"""Regression tests for the local-only HTTP security boundary."""

from __future__ import annotations

import asyncio
import io
import logging
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

import httpx2 as httpx
import uvicorn
from fastapi import Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.logging import SanitizedServerExceptionFilter, TextFormatter, configure_logging
from app.core.middleware import MAX_API_REQUEST_BODY_BYTES, RequestBodyLimitMiddleware
from app.main import create_app
from app.parsers import engine


def test_host_validation_checks_hosts_and_ports(
    client: TestClient,
) -> None:
    allowed = ["localhost", "localhost:3000", "127.0.0.1", "127.0.0.1:8000", "[::1]", "[::1]:8000"]
    rejected = [
        "localhost:0", "localhost:99999", "localhost:notaport", "localhost:",
        "localhost:" + ("9" * 5000), "attacker.example", "127.0.0.1:-1",
    ]
    for host in allowed:
        assert client.get("/api/v1/health", headers={"host": host}).status_code == 200
    for host in rejected:
        response = client.get("/api/v1/health", headers={"host": host})
        assert response.status_code == 400, host
        assert response.headers["x-content-type-options"] == "nosniff"


def test_origin_guard_accepts_only_configured_frontend_origins(
    client: TestClient, sample_repo: Path
) -> None:
    for origin in (None, "http://127.0.0.1:3000", "http://localhost:3000", "http://[::1]:3000"):
        headers = {"origin": origin} if origin is not None else {}
        response = client.post("/api/v1/repos", headers=headers, json={"path": str(sample_repo)})
        assert response.status_code != 403, origin

    rejected = [
        "null", "not-an-origin", "http://127.0.0.1:3001", "http://127.0.0.1:0",
        "http://127.0.0.1:", "https://attacker.example", "http://127.0.0.1:3000/path",
    ]
    for origin in rejected:
        response = client.post(
            "/api/v1/repos", headers={"origin": origin}, json={"path": str(sample_repo)}
        )
        assert response.status_code == 403, origin
        assert response.json()["error"]["code"] == "untrusted_origin"

    repeated = client.post(
        "/api/v1/repos",
        headers=[("origin", "http://127.0.0.1:3000"), ("origin", "http://localhost:3000")],
        json={"path": str(sample_repo)},
    )
    assert repeated.status_code == 403


def test_configured_e2e_origin_uses_its_exact_ephemeral_port(
    settings: Settings, sample_repo: Path, monkeypatch
) -> None:
    monkeypatch.setenv("REPO_ATLAS_ALLOWED_ORIGINS", "http://127.0.0.1:43127")
    with TestClient(create_app(settings)) as client:
        allowed = client.post(
            "/api/v1/repos",
            headers={"origin": "http://127.0.0.1:43127"},
            json={"path": str(sample_repo)},
        )
        wrong_port = client.post(
            "/api/v1/repos",
            headers={"origin": "http://127.0.0.1:43128"},
            json={"path": str(sample_repo)},
        )
    assert allowed.status_code == 201
    assert wrong_port.status_code == 403


def test_versioned_api_enforces_request_body_limit_and_accepts_normal_body(
    client: TestClient, sample_repo: Path
) -> None:
    oversized = client.post(
        "/api/v1/repos",
        content=b"x" * (1_048_576 + 1),
        headers={"content-type": "application/json"},
    )
    normal = client.post("/api/v1/repos", json={"path": str(sample_repo)})

    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "request_too_large"
    assert normal.status_code == 201


def test_request_body_limit_counts_chunked_streams() -> None:
    received = [
        {"type": "http.request", "body": b"123", "more_body": True},
        {"type": "http.request", "body": b"456", "more_body": False},
    ]
    sent: list[dict[str, object]] = []

    async def receive() -> dict[str, object]:
        return received.pop(0)

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    async def application(scope, app_receive, app_send) -> None:
        while (await app_receive()).get("more_body"):
            pass
        await app_send({"type": "http.response.start", "status": 200, "headers": []})
        await app_send({"type": "http.response.body", "body": b"ok"})

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/test",
        "headers": [],
    }
    limiter = RequestBodyLimitMiddleware(application, max_bytes=5)

    asyncio.run(limiter(scope, receive, send))

    assert sent[0]["status"] == 413
    assert b"request_too_large" in sent[1]["body"]


def test_request_body_limit_coalesces_thousands_of_fragments_and_bounds_oversize() -> None:
    async def run_fragmented_case(payload: bytes, *, max_bytes: int):
        sent: list[dict[str, object]] = []
        received_count = 0
        replayed: list[dict[str, object]] = []
        offset = 0

        async def receive():
            nonlocal offset, received_count
            received_count += 1
            if offset >= len(payload):
                return {"type": "http.request", "body": b"", "more_body": False}
            end = min(offset + 128, len(payload))
            message = {
                "type": "http.request",
                "body": payload[offset:end],
                "more_body": end < len(payload),
            }
            offset = end
            return message

        async def send(message):
            sent.append(message)

        async def application(_scope, app_receive, app_send):
            while True:
                message = await app_receive()
                replayed.append(message)
                if not message.get("more_body", False):
                    break
            await app_send({"type": "http.response.start", "status": 200, "headers": []})
            await app_send({"type": "http.response.body", "body": b"ok"})

        scope = {"type": "http", "method": "POST", "path": "/api/v1/test", "headers": []}
        await RequestBodyLimitMiddleware(application, max_bytes=max_bytes)(scope, receive, send)
        return sent, received_count, replayed

    payload = b"a" * MAX_API_REQUEST_BODY_BYTES
    sent, received_count, replayed = asyncio.run(
        run_fragmented_case(payload, max_bytes=MAX_API_REQUEST_BODY_BYTES)
    )
    assert received_count == MAX_API_REQUEST_BODY_BYTES // 128
    assert len(replayed) == 1
    assert replayed[0]["body"] == payload
    assert replayed[0]["more_body"] is False
    assert sent[0]["status"] == 200

    calls: list[bool] = []
    async def receive_oversized():
        return {"type": "http.request", "body": b"x", "more_body": True}

    async def send_oversized(message):
        oversized_sent.append(message)

    async def oversized_handler(_scope, _receive, _send):
        calls.append(True)

    oversized_sent: list[dict[str, object]] = []
    scope = {"type": "http", "method": "POST", "path": "/api/v1/test", "headers": []}
    asyncio.run(
        RequestBodyLimitMiddleware(oversized_handler, max_bytes=1024)(
            scope, receive_oversized, send_oversized
        )
    )
    assert oversized_sent[0]["status"] == 413
    assert calls == []


def test_request_body_limit_rejects_malformed_lengths_and_handles_disconnects() -> None:
    async def run_case(headers, receive):
        sent: list[dict[str, object]] = []
        calls: list[bool] = []

        async def send(message):
            sent.append(message)

        async def application(_scope, _receive, _send):
            calls.append(True)

        scope = {"type": "http", "method": "POST", "path": "/api/v1/test", "headers": headers}
        await RequestBodyLimitMiddleware(application)(scope, receive, send)
        return sent, calls

    async def empty_body():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def broken_receive():
        raise OSError("client disconnected")

    async def malformed_receive():
        return None

    async def wrong_message_type():
        return {"type": "websocket.receive", "bytes": b"partial"}

    async def non_bytes_body():
        return {"type": "http.request", "body": "not bytes", "more_body": False}

    partial_messages = iter([
        {"type": "http.request", "body": b"partial", "more_body": True},
        {"type": "http.disconnect"},
    ])

    async def disconnected_after_partial():
        return next(partial_messages)

    malformed, malformed_calls = asyncio.run(run_case([(b"content-length", b"1x")], empty_body))
    assert malformed[0]["status"] == 400
    assert malformed_calls == []

    for invalid_receive in (malformed_receive, wrong_message_type, non_bytes_body):
        invalid, invalid_calls = asyncio.run(run_case([], invalid_receive))
        assert invalid[0]["status"] == 400
        assert invalid_calls == []

    mismatch, mismatch_calls = asyncio.run(
        run_case([(b"content-length", b"2")], empty_body)
    )
    assert mismatch[0]["status"] == 400
    assert mismatch_calls == []

    disconnected, disconnected_calls = asyncio.run(run_case([], broken_receive))
    assert disconnected == []
    assert disconnected_calls == []

    partial_disconnect, partial_disconnect_calls = asyncio.run(
        run_case([], disconnected_after_partial)
    )
    assert partial_disconnect == []
    assert partial_disconnect_calls == []


def test_real_uvicorn_limits_chunked_and_content_length_bodies_before_dispatch(
    settings: Settings,
) -> None:
    app = create_app(settings)
    calls: list[str] = []
    consumed_bodies: list[bytes] = []

    @app.post("/api/v1/test/body-ignored")
    async def body_ignored() -> dict[str, str]:
        calls.append("called")
        return {"result": "ok"}

    @app.post("/api/v1/test/body-consumed")
    async def body_consumed(request: Request) -> dict[str, int]:
        body = await request.body()
        consumed_bodies.append(body)
        return {"length": len(body)}

    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_socket.bind(("127.0.0.1", 0))
    server_socket.listen(128)
    port = server_socket.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, lifespan="on"))
    thread = threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[server_socket])))
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started, "Uvicorn failed to start on its ephemeral loopback socket"

        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10) as client:
            oversized = client.post(
                "/api/v1/test/body-ignored",
                content=iter([b"x" * 300_000, b"y" * 300_000, b"z" * 300_000, b"w" * 300_000]),
            )
            assert oversized.request.headers.get("transfer-encoding") == "chunked"
            assert oversized.status_code == 413
            assert oversized.json()["error"]["code"] == "request_too_large"
            assert calls == [], "Oversized body reached an endpoint that ignores bodies"

            valid_chunked = client.post(
                "/api/v1/test/body-ignored", content=iter([b"valid ", b"chunked body"])
            )
            assert valid_chunked.request.headers.get("transfer-encoding") == "chunked"
            assert valid_chunked.status_code == 200
            assert valid_chunked.json() == {"result": "ok"}
            assert calls == ["called"]

            valid_content_length = client.post(
                "/api/v1/test/body-ignored", content=b"ordinary body"
            )
            assert valid_content_length.request.headers.get("content-length") == str(len(b"ordinary body"))
            assert valid_content_length.status_code == 200
            assert calls == ["called", "called"]

            chunked_payload = b"chunked payload split across many chunks"
            consumed_chunked = client.post(
                "/api/v1/test/body-consumed",
                content=iter([chunked_payload[:9], chunked_payload[9:23], chunked_payload[23:]]),
            )
            assert consumed_chunked.request.headers.get("transfer-encoding") == "chunked"
            assert consumed_chunked.status_code == 200
            assert consumed_chunked.json() == {"length": len(chunked_payload)}
            assert consumed_bodies[-1] == chunked_payload

            content_length_payload = b"ordinary content-length payload"
            consumed_content_length = client.post(
                "/api/v1/test/body-consumed", content=content_length_payload
            )
            assert consumed_content_length.request.headers.get("content-length") == str(
                len(content_length_payload)
            )
            assert consumed_content_length.status_code == 200
            assert consumed_content_length.json() == {"length": len(content_length_payload)}
            assert consumed_bodies[-1] == content_length_payload
    finally:
        server.should_exit = True
        thread.join(timeout=10)

    assert not thread.is_alive(), "Uvicorn did not shut down cleanly"


def test_api_responses_include_security_headers(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.headers["content-security-policy"] == (
        "default-src 'none'; object-src 'none'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    )
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_security_headers_cover_rejections_and_documentation_routes(
    client: TestClient, sample_repo: Path
) -> None:
    responses = [
        client.get("/api/v1/health", headers={"host": "untrusted.example"}),
        client.post("/api/v1/repos", headers={"origin": "https://untrusted.example"}, json={"path": str(sample_repo)}),
        client.post("/api/v1/repos", content=b"x" * (1_048_576 + 1), headers={"content-type": "application/json"}),
    ]
    for response in responses:
        assert response.status_code in {400, 403, 413}
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]

    docs = client.get("/api/docs")
    schema = client.get("/api/openapi.json")
    for response in (docs, schema):
        assert response.status_code == 200
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
    # Swagger UI loads its UI assets from a CDN; API CSP is scoped to /api/v1.
    assert "content-security-policy" not in docs.headers
    assert "content-security-policy" not in schema.headers


def test_sensitive_request_data_and_exception_messages_are_not_logged(
    settings: Settings, monkeypatch
) -> None:
    api_key = "sk-test-sensitive-api-key-123456"
    auth_header = "Bearer authorization-header-secret"
    query_secret = "query-secret-value"
    body_secret = "private-ai-prompt-sentinel"
    monkeypatch.setenv("REPO_ATLAS_AI_API_KEY", api_key)
    app = create_app(settings)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(TextFormatter())
    root_logger = logging.getLogger()
    root_logger.addHandler(handler)

    @app.post("/api/v1/test/log-redaction")
    def expose_exception() -> None:
        raise RuntimeError(body_secret)

    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.post(
                "/api/v1/test/log-redaction?search=" + query_secret,
                headers={"authorization": auth_header},
                json={"prompt": body_secret},
            )
        logging.getLogger("uvicorn.access").info("%s", query_secret)
    finally:
        root_logger.removeHandler(handler)
        handler.close()

    logs = stream.getvalue()
    assert response.status_code == 500
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert "RuntimeError" in logs
    assert "request_failed" in logs or "unhandled_error" in logs
    assert api_key not in logs
    assert auth_header not in logs
    assert query_secret not in logs
    assert body_secret not in logs
    assert logging.getLogger("uvicorn.access").disabled


def test_real_uvicorn_sanitizes_uncaught_and_post_header_exceptions(
    settings: Settings,
) -> None:
    secret = "uvicorn-secret-marker-9f73d2"
    app = create_app(settings)

    @app.get("/api/v1/test/server-error")
    def server_error() -> None:
        raise RuntimeError(f"private request detail {secret}")

    @app.get("/api/v1/test/stream-error")
    async def stream_error() -> StreamingResponse:
        async def content():
            yield b"partial response"
            raise RuntimeError(f"private stream detail {secret}")

        return StreamingResponse(content(), media_type="text/plain")

    log_stream = io.StringIO()
    handler = logging.StreamHandler(log_stream)
    handler.setFormatter(TextFormatter())
    logging.getLogger().addHandler(handler)
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_socket.bind(("127.0.0.1", 0))
    server_socket.listen(128)
    port = server_socket.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=True, lifespan="on"))
    thread = threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[server_socket])))
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started, "Uvicorn failed to start on its ephemeral loopback socket"

        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5) as client:
            failed = client.get("/api/v1/test/server-error")
            assert failed.status_code == 500
            assert failed.json()["error"]["code"] == "internal_error"
            assert failed.headers["x-content-type-options"] == "nosniff"

        with socket.create_connection(("127.0.0.1", port), timeout=5) as stream_socket:
            stream_socket.sendall(
                f"GET /api/v1/test/stream-error HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode("ascii")
            )
            received = bytearray()
            while True:
                chunk = stream_socket.recv(4096)
                if not chunk:
                    break
                received.extend(chunk)
        assert received.startswith(b"HTTP/1.1 200")
        assert b"partial response" in received
        assert b"transfer-encoding: chunked" in received.lower()
        assert not received.endswith(b"0\r\n\r\n"), "Failed stream looked successfully complete"
        assert secret.encode() not in received
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        logging.getLogger().removeHandler(handler)
        handler.close()

    assert not thread.is_alive(), "Uvicorn did not shut down cleanly"
    logs = log_stream.getvalue()
    assert secret not in logs
    assert "Traceback (most recent call last)" not in logs
    assert "RuntimeError" in logs
    assert "asgi_exception_sanitized" in logs


def test_server_exception_filter_preserves_unrelated_server_diagnostics() -> None:
    sanitizer = SanitizedServerExceptionFilter()

    try:
        raise RuntimeError("useful unrelated server detail")
    except RuntimeError:
        unrelated_uvicorn = logging.LogRecord(
            "uvicorn.error", logging.ERROR, __file__, 1,
            "Uvicorn startup diagnostic", (), sys.exc_info(),
        )
        unrelated_starlette = logging.LogRecord(
            "starlette.error", logging.ERROR, __file__, 1,
            "Starlette diagnostic", (), sys.exc_info(),
        )

    for record, message in (
        (unrelated_uvicorn, "Uvicorn startup diagnostic"),
        (unrelated_starlette, "Starlette diagnostic"),
    ):
        assert sanitizer.filter(record) is True
        assert record.getMessage() == message
        assert record.exc_info is not None
        assert "useful unrelated server detail" in "".join(traceback.format_exception(*record.exc_info))


def test_configure_logging_preserves_starlette_handlers_and_targeted_uvicorn_filter(
    settings: Settings,
) -> None:
    root = logging.getLogger()
    starlette = logging.getLogger("starlette.error")
    uvicorn = logging.getLogger("uvicorn")
    uvicorn_error = logging.getLogger("uvicorn.error")
    uvicorn_access = logging.getLogger("uvicorn.access")
    httpx_logger = logging.getLogger("httpx")
    loggers = (root, starlette, uvicorn, uvicorn_error, uvicorn_access, httpx_logger)
    original = {
        logger.name: (
            list(logger.handlers),
            list(logger.filters),
            logger.level,
            logger.propagate,
            logger.disabled,
        )
        for logger in loggers
    }
    custom_handler = logging.StreamHandler(io.StringIO())
    starlette.handlers[:] = [custom_handler]
    starlette.propagate = False

    try:
        configure_logging(settings)

        assert starlette.handlers == [custom_handler]
        assert starlette.propagate is False

        try:
            raise RuntimeError("uvicorn request secret")
        except RuntimeError:
            record = logging.LogRecord(
                "uvicorn.error", logging.ERROR, __file__, 1,
                "Exception in ASGI application\n", (), sys.exc_info(),
            )
        assert all(filter_.filter(record) for filter_ in uvicorn_error.filters)
        assert record.getMessage() == "asgi_exception_sanitized"
        assert record.exc_info is None
        assert record.error_type == "RuntimeError"
    finally:
        for logger in loggers:
            handlers, filters, level, propagate, disabled = original[logger.name]
            logger.handlers[:] = handlers
            logger.filters[:] = filters
            logger.setLevel(level)
            logger.propagate = propagate
            logger.disabled = disabled
        custom_handler.close()


def test_unexpected_parser_errors_do_not_log_or_return_exception_messages(
    monkeypatch, caplog
) -> None:
    secret = "parser-input-secret-sentinel"

    class BrokenAdapter:
        def parse(self, _source: bytes):
            raise RuntimeError(secret)

    monkeypatch.setattr(engine, "adapter_for", lambda _language: BrokenAdapter())

    with caplog.at_level(logging.ERROR, logger=engine.__name__):
        result = engine.parse_source("python", b"sensitive source")

    assert result.error == "Parser error: RuntimeError."
    assert any(record.error_type == "RuntimeError" for record in caplog.records)
    assert secret not in caplog.text
