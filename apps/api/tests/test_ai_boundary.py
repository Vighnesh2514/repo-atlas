"""Phase 6 API boundary tests.

The assistant routes are explicit; there is no generic non-AI ask endpoint, and
provider invocation is covered by the assistant tests.
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_no_generic_ask_routes_exist(client: TestClient) -> None:
    assert client.get("/api/v1/repos/1/ask").status_code == 404
    assert client.post("/api/v1/repos/1/ask", json={"question": "x"}).status_code == 404
    assert client.get("/api/v1/repos/1/ask/preview").status_code == 404
    assert (
        client.post(
            "/api/v1/repos/1/ask/preview", json={"question": "x"}
        ).status_code
        == 404
    )


def test_only_expected_ai_routes_exist(client: TestClient) -> None:
    paths = {
        path
        for path in client.get("/api/openapi.json").json()["paths"]
        if "/ai" in path
    }

    assert paths == {
        "/api/v1/repos/{repo_id}/ai/status",
        "/api/v1/repos/{repo_id}/ai/consent",
        "/api/v1/repos/{repo_id}/ai/preview",
        "/api/v1/repos/{repo_id}/ai/ask",
    }


def test_ai_routes_do_not_leak_on_unknown_repository(client: TestClient) -> None:
    response = client.get("/api/v1/repos/1/ai/status")
    assert response.status_code == 404
    assert "provider_timeout" not in response.text
    assert "sk-" not in response.text
