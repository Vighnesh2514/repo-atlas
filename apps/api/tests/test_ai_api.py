"""Phase 5.3 Stage 1 AI status and consent API tests."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ai.consent import consent_key
from app.core.config import Settings
from app.main import create_app


def configured_settings(settings: Settings, **overrides) -> Settings:
    base = replace(
        settings,
        ai_enabled=True,
        ai_provider="mock",
        ai_model="mock-model",
    )
    return replace(base, **overrides)


def make_repo(client: TestClient, tmp_path: Path, name: str = "repo") -> dict:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    response = client.post("/api/v1/repos", json={"path": str(root)})
    assert response.status_code == 201, response.text
    return response.json()


def status(client: TestClient, repo_id: int) -> dict:
    response = client.get(f"/api/v1/repos/{repo_id}/ai/status")
    assert response.status_code == 200, response.text
    return response.json()


def grant(client: TestClient, repo_id: int, fingerprint: str) -> dict:
    response = client.post(
        f"/api/v1/repos/{repo_id}/ai/consent",
        json={
            "config_fingerprint": fingerprint,
            "acknowledge_source_transmission": True,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_ai_is_disabled_and_unconfigured_by_default(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(client, tmp_path)
    payload = status(client, repo["id"])

    assert payload["enabled"] is False
    assert payload["configured"] is False
    assert payload["provider"] == "none"
    assert payload["model"] is None
    assert payload["consent_required"] is False
    assert payload["consented"] is False
    assert payload["consent_current"] is False
    assert payload["config_fingerprint"].startswith("sha256:")
    assert "api_key" not in payload
    assert "base_url" not in payload


def test_configured_mock_status_requires_consent(
    settings: Settings, tmp_path: Path
) -> None:
    with TestClient(create_app(configured_settings(settings))) as client:
        repo = make_repo(client, tmp_path)
        payload = status(client, repo["id"])

    assert payload["enabled"] is True
    assert payload["configured"] is True
    assert payload["provider"] == "mock"
    assert payload["model"] == "mock-model"
    assert payload["local"] is True
    assert payload["config_error"] is None
    assert payload["consent_required"] is True
    assert payload["consented"] is False
    assert payload["limits"]["context_tokens"] == 6000


def test_consent_can_be_granted_and_revoked(
    settings: Settings, tmp_path: Path
) -> None:
    with TestClient(create_app(configured_settings(settings))) as client:
        repo = make_repo(client, tmp_path)
        before = status(client, repo["id"])

        granted = grant(client, repo["id"], before["config_fingerprint"])
        assert granted["consented"] is True
        assert granted["consent_current"] is True
        assert granted["consent_required"] is False
        assert granted["consented_at"]
        assert granted["consented_provider"] == "mock"
        assert granted["consented_model"] == "mock-model"

        assert status(client, repo["id"])["consent_current"] is True

        from app.ai.review_report_store import get_report, register_report
        from app.core.errors import AppError

        report_id = register_report(
            repo["id"],
            {"status": "no_findings", "findings": [], "citations": []},
            {"evidence": []},
            root_path=str(tmp_path),
        )
        assert report_id is not None
        assert get_report(repo["id"], report_id).report_id == report_id

        revoked = client.delete(f"/api/v1/repos/{repo['id']}/ai/consent")
        assert revoked.status_code == 200
        body = revoked.json()
        assert body["consented"] is False
        assert body["consent_current"] is False
        assert body["consent_required"] is True
        with pytest.raises(AppError):
            get_report(repo["id"], report_id)


def test_consent_requires_explicit_acknowledgement(
    settings: Settings, tmp_path: Path
) -> None:
    with TestClient(create_app(configured_settings(settings))) as client:
        repo = make_repo(client, tmp_path)
        fingerprint = status(client, repo["id"])["config_fingerprint"]
        response = client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": fingerprint,
                "acknowledge_source_transmission": False,
            },
        )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "consent_acknowledgement_required"


def test_consent_rejects_a_changed_fingerprint(
    settings: Settings, tmp_path: Path
) -> None:
    with TestClient(create_app(configured_settings(settings))) as client:
        repo = make_repo(client, tmp_path)
        response = client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": "sha256:" + "0" * 64,
                "acknowledge_source_transmission": True,
            },
        )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "consent_fingerprint_mismatch"


def test_consent_rejects_malformed_fingerprint(
    settings: Settings, tmp_path: Path
) -> None:
    with TestClient(create_app(configured_settings(settings))) as client:
        repo = make_repo(client, tmp_path)
        response = client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": "not-a-fingerprint",
                "acknowledge_source_transmission": True,
            },
        )

    assert response.status_code == 422


def test_consent_is_disabled_when_ai_is_off(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(client, tmp_path)
    response = client.post(
        f"/api/v1/repos/{repo['id']}/ai/consent",
        json={
            "config_fingerprint": "sha256:" + "0" * 64,
            "acknowledge_source_transmission": True,
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ai_disabled"


def test_misconfigured_provider_is_reported_safely(
    settings: Settings, tmp_path: Path
) -> None:
    broken = replace(
        settings,
        ai_enabled=True,
        ai_provider="openai_compatible",
        ai_model="",
        ai_base_url="https://example.invalid/v1",
        ai_api_key="sk-secret-value",
    )
    with TestClient(create_app(broken)) as client:
        repo = make_repo(client, tmp_path)
        payload = status(client, repo["id"])
        response = client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": payload["config_fingerprint"],
                "acknowledge_source_transmission": True,
            },
        )

    assert payload["configured"] is False
    assert payload["config_error"] == "model_required"
    assert payload["consent_required"] is False
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ai_not_configured"
    assert "sk-secret-value" not in response.text


def test_repository_scope_and_consent_isolation(
    settings: Settings, tmp_path: Path
) -> None:
    with TestClient(create_app(configured_settings(settings))) as client:
        repo_a = make_repo(client, tmp_path, "repo-a")
        repo_b = make_repo(client, tmp_path, "repo-b")
        fingerprint = status(client, repo_a["id"])["config_fingerprint"]

        grant(client, repo_a["id"], fingerprint)

        assert status(client, repo_a["id"])["consent_current"] is True
        other = status(client, repo_b["id"])
        assert other["consented"] is False
        assert other["consent_required"] is True


def test_repository_deletion_removes_consent(
    settings: Settings, tmp_path: Path
) -> None:
    configured = configured_settings(settings)
    with TestClient(create_app(configured)) as client:
        repo = make_repo(client, tmp_path)
        fingerprint = status(client, repo["id"])["config_fingerprint"]
        grant(client, repo["id"], fingerprint)

        response = client.delete(f"/api/v1/repos/{repo['id']}")
        assert response.status_code == 204

    connection = sqlite3.connect(configured.database_path)
    try:
        row = connection.execute(
            "SELECT 1 FROM settings WHERE key = ?", (consent_key(repo["id"]),)
        ).fetchone()
    finally:
        connection.close()

    assert row is None


def test_configuration_change_invalidates_consent(
    settings: Settings, tmp_path: Path
) -> None:
    first = configured_settings(settings, ai_model="model-a")
    with TestClient(create_app(first)) as client:
        repo = make_repo(client, tmp_path)
        fingerprint = status(client, repo["id"])["config_fingerprint"]
        grant(client, repo["id"], fingerprint)

    second = configured_settings(settings, ai_model="model-b")
    with TestClient(create_app(second)) as client:
        payload = status(client, repo["id"])

    assert payload["consented"] is True
    assert payload["consent_current"] is False
    assert payload["consent_required"] is True


def test_invalid_api_key_is_reported_and_cannot_be_consented(
    settings: Settings, tmp_path: Path
) -> None:
    invalid = replace(
        settings,
        ai_enabled=True,
        ai_provider="openai_compatible",
        ai_model="model",
        ai_base_url="https://example.invalid/v1",
        ai_api_key="sk-safe\r\nInjected: value",
    )
    with TestClient(create_app(invalid)) as client:
        repo = make_repo(client, tmp_path)
        payload = status(client, repo["id"])
        response = client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": payload["config_fingerprint"],
                "acknowledge_source_transmission": True,
            },
        )

    assert payload["configured"] is False
    assert payload["config_error"] == "invalid_api_key"
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ai_not_configured"
    assert "Injected" not in response.text


def test_status_hides_provider_key_and_endpoint(
    settings: Settings, tmp_path: Path
) -> None:
    remote = replace(
        settings,
        ai_enabled=True,
        ai_provider="openai_compatible",
        ai_model="remote-model",
        ai_base_url="https://api.example.invalid/v1",
        ai_api_key="sk-super-secret",
    )
    with TestClient(create_app(remote)) as client:
        repo = make_repo(client, tmp_path)
        response = client.get(f"/api/v1/repos/{repo['id']}/ai/status")

    assert response.status_code == 200
    assert "sk-super-secret" not in response.text
    assert "api.example.invalid" not in response.text
    assert "base_url" not in response.text
    assert "api_key" not in response.text


def test_unknown_repository_returns_404(
    settings: Settings, tmp_path: Path
) -> None:
    with TestClient(create_app(configured_settings(settings))) as client:
        assert client.get("/api/v1/repos/9999/ai/status").status_code == 404
        assert (
            client.delete("/api/v1/repos/9999/ai/consent").status_code == 404
        )
