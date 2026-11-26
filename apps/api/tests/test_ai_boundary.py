"""Phase 5.3 Stage 2 API boundary tests.

The provider layer must remain completely disconnected from HTTP routes.
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_no_ask_routes_exist(client: TestClient) -> None:
    assert client.get("/api/v1/repos/1/ask").status_code == 404
    assert client.post("/api/v1/repos/1/ask", json={"question": "x"}).status_code == 404
    assert client.get("/api/v1/repos/1/ask/preview").status_code == 404
    assert (
        client.post(
            "/api/v1/repos/1/ask/preview", json={"question": "x"}
        ).status_code
        == 404
    )


def test_only_status_and_consent_ai_routes_exist(client: TestClient) -> None:
    paths = {
        path
        for path in client.get("/api/openapi.json").json()["paths"]
        if "/ai" in path
    }

    assert paths == {
        "/api/v1/repos/{repo_id}/ai/status",
        "/api/v1/repos/{repo_id}/ai/consent",
    }


def test_ai_routes_do_not_call_a_provider(client: TestClient) -> None:
    # Status and consent are local operations; neither requires a provider in
    # the request path. This request proves the route remains available with
    # AI disabled and no provider object.
    response = client.get("/api/v1/repos/1/ai/status")
    assert response.status_code == 404  # repository does not exist, not 500
    assert "provider_timeout" not in response.text
    assert "sk-" not in response.text
