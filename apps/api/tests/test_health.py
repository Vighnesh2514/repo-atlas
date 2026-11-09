"""Contract tests for GET /api/v1/health."""

from __future__ import annotations

from fastapi.testclient import TestClient

EXPECTED_PAYLOAD = {
    "status": "ok",
    "service": "repo-atlas-api",
    "version": "0.1.0",
}


def test_health_returns_expected_payload(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == EXPECTED_PAYLOAD


def test_health_has_exact_field_set(client: TestClient) -> None:
    payload = client.get("/api/v1/health").json()

    assert set(payload) == {"status", "service", "version"}
    assert all(isinstance(value, str) for value in payload.values())


def test_health_is_json(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.headers["content-type"].startswith("application/json")


def test_health_does_not_expose_internal_configuration(client: TestClient, settings) -> None:
    body = client.get("/api/v1/health").text

    assert str(settings.data_dir) not in body
    assert "atlas.db" not in body
    assert "sqlite" not in body.lower()


def test_request_id_is_generated(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.headers.get("x-request-id")


def test_caller_supplied_request_id_is_echoed(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"x-request-id": "phase-1-test"})

    assert response.headers["x-request-id"] == "phase-1-test"


def test_baseline_security_headers(client: TestClient) -> None:
    headers = client.get("/api/v1/health").headers

    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"
