"""Error envelope and information-leak tests."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.errors import AppError
from app.main import create_app


def test_unknown_route_returns_structured_error(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "http_404"
    assert isinstance(body["error"]["message"], str)


def test_method_not_allowed_returns_structured_error(client: TestClient) -> None:
    response = client.post("/api/v1/health")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "http_405"


def test_app_error_is_rendered_with_its_code(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/test/app-error")
    def raise_app_error() -> None:
        raise AppError("Repository path is invalid.", code="invalid_path", status_code=418)

    with TestClient(app) as client:
        response = client.get("/test/app-error")

    assert response.status_code == 418
    assert response.json() == {
        "error": {"code": "invalid_path", "message": "Repository path is invalid."}
    }


def test_unexpected_errors_do_not_leak_internals(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/test/boom")
    def boom() -> None:
        raise RuntimeError("C:/secret/internal/path/detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/test/boom")

    assert response.status_code == 500
    assert response.json() == {"error": {"code": "internal_error", "message": "Internal server error."}}
    assert "secret" not in response.text
    assert "Traceback" not in response.text


def test_validation_errors_use_the_same_envelope(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/test/validated")
    def validated(limit: int) -> dict[str, int]:
        return {"limit": limit}

    with TestClient(app) as client:
        response = client.get("/test/validated", params={"limit": "not-a-number"})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"]["errors"][0]["loc"] == ["query", "limit"]


def test_docs_are_mounted_under_api() -> None:
    from app.main import app as application

    assert application.docs_url == "/api/docs"
    assert application.openapi_url == "/api/openapi.json"


def test_app_state_is_available_to_handlers(app: FastAPI) -> None:
    assert app.state.settings is not None
