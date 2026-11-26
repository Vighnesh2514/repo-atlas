"""Phase 5.3 Stage 1 configuration tests."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from app.ai.config import resolve_ai_config
from app.core.config import build_settings


def make_settings(tmp_path: Path, **overrides):
    base = build_settings(
        environment="test",
        log_level="WARNING",
        log_json=False,
        data_dir=tmp_path / "data",
    )
    return replace(base, **overrides)


def test_ai_is_disabled_by_default(tmp_path: Path) -> None:
    config = resolve_ai_config(make_settings(tmp_path))

    assert config.enabled is False
    assert config.configured is False
    assert config.provider == "none"
    assert config.error is None
    assert config.local is False
    assert config.fingerprint.startswith("sha256:")
    assert len(config.fingerprint) == 71


def test_ai_environment_variables_are_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("REPO_ATLAS_AI_ENABLED", "true")
    monkeypatch.setenv("REPO_ATLAS_AI_PROVIDER", "mock")
    monkeypatch.setenv("REPO_ATLAS_AI_MODEL", "mock-model")
    monkeypatch.setenv("REPO_ATLAS_AI_TIMEOUT_SECONDS", "15")
    monkeypatch.setenv("REPO_ATLAS_AI_MAX_CONTEXT_TOKENS", "4096")
    monkeypatch.setenv("REPO_ATLAS_AI_MAX_OUTPUT_TOKENS", "512")
    monkeypatch.setenv("REPO_ATLAS_AI_TEMPERATURE", "0.2")
    monkeypatch.setenv("REPO_ATLAS_AI_MAX_RETRIES", "0")

    settings = build_settings(
        environment="test",
        log_level="WARNING",
        log_json=False,
        data_dir=tmp_path / "data",
    )

    assert settings.ai_enabled is True
    assert settings.ai_provider == "mock"
    assert settings.ai_model == "mock-model"
    assert settings.ai_timeout_seconds == 15
    assert settings.ai_max_context_tokens == 4096
    assert settings.ai_max_output_tokens == 512
    assert settings.ai_temperature == 0.2
    assert settings.ai_max_retries == 0
    assert resolve_ai_config(settings).configured is True


def test_api_key_is_not_stored_in_the_fingerprint(tmp_path: Path) -> None:
    first = make_settings(
        tmp_path,
        ai_enabled=True,
        ai_provider="openai_compatible",
        ai_model="model",
        ai_base_url="https://example.invalid/v1",
        ai_api_key="sk-first-key",
    )
    second = replace(first, ai_api_key="sk-second-key")

    assert resolve_ai_config(first).fingerprint == resolve_ai_config(second).fingerprint


def test_fingerprint_changes_with_relevant_configuration(tmp_path: Path) -> None:
    base = make_settings(
        tmp_path,
        ai_enabled=True,
        ai_provider="openai_compatible",
        ai_model="model",
        ai_base_url="https://example.invalid/v1",
        ai_api_key="key",
    )
    baseline = resolve_ai_config(base).fingerprint

    assert resolve_ai_config(replace(base, ai_model="other")).fingerprint != baseline
    assert (
        resolve_ai_config(replace(base, ai_base_url="https://other.invalid/v1")).fingerprint
        != baseline
    )
    assert resolve_ai_config(replace(base, ai_max_output_tokens=900)).fingerprint != baseline


def test_mock_provider_is_valid_in_development(tmp_path: Path) -> None:
    config = resolve_ai_config(
        make_settings(tmp_path, ai_enabled=True, ai_provider="mock", ai_model="")
    )

    assert config.configured is True
    assert config.local is True
    assert config.model == "mock"
    assert config.error is None


def test_mock_provider_is_rejected_in_production(tmp_path: Path) -> None:
    base = make_settings(tmp_path, ai_enabled=True, ai_provider="mock")
    production = replace(base, environment="production")

    assert resolve_ai_config(production).configured is False
    assert resolve_ai_config(production).error == "mock_provider_not_allowed"


def test_unknown_provider_is_rejected(tmp_path: Path) -> None:
    config = resolve_ai_config(
        make_settings(tmp_path, ai_enabled=True, ai_provider="unknown")
    )

    assert config.configured is False
    assert config.error == "unsupported_provider"


def test_remote_provider_requires_model_url_and_key(tmp_path: Path) -> None:
    missing_model = resolve_ai_config(
        make_settings(tmp_path, ai_enabled=True, ai_provider="openai_compatible")
    )
    assert missing_model.error == "model_required"

    missing_url = resolve_ai_config(
        make_settings(
            tmp_path,
            ai_enabled=True,
            ai_provider="openai_compatible",
            ai_model="model",
        )
    )
    assert missing_url.error == "base_url_required"

    missing_key = resolve_ai_config(
        make_settings(
            tmp_path,
            ai_enabled=True,
            ai_provider="openai_compatible",
            ai_model="model",
            ai_base_url="https://example.invalid/v1",
        )
    )
    assert missing_key.error == "api_key_required"


def test_remote_http_is_rejected_but_loopback_http_is_allowed(tmp_path: Path) -> None:
    remote_http = resolve_ai_config(
        make_settings(
            tmp_path,
            ai_enabled=True,
            ai_provider="openai_compatible",
            ai_model="model",
            ai_base_url="http://example.invalid/v1",
            ai_api_key="key",
        )
    )
    assert remote_http.error == "insecure_remote_endpoint"

    local_http = resolve_ai_config(
        make_settings(
            tmp_path,
            ai_enabled=True,
            ai_provider="openai_compatible",
            ai_model="model",
            ai_base_url="http://127.0.0.1:11434/v1",
        )
    )
    assert local_http.configured is True
    assert local_http.local is True


def test_invalid_api_key_is_reported_by_config(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    invalid = replace(
        settings,
        ai_enabled=True,
        ai_provider="openai_compatible",
        ai_model="model",
        ai_base_url="https://example.invalid/v1",
        ai_api_key="sk-safe\r\nInjected: value",
    )
    config = resolve_ai_config(invalid)

    assert config.configured is False
    assert config.error == "invalid_api_key"
    assert "Injected" not in repr(config)


def test_control_characters_in_api_key_are_rejected() -> None:
    from app.ai.config import api_key_is_valid

    assert api_key_is_valid("sk-normal-key_123") is True
    assert api_key_is_valid(None) is True
    assert api_key_is_valid("sk-key\n") is False
    assert api_key_is_valid("sk-key\r") is False
    assert api_key_is_valid("sk-key\x00") is False
    assert api_key_is_valid("sk-key\tvalue") is False
    assert api_key_is_valid("sk-key-\u00e9") is False


def test_url_credentials_and_invalid_urls_are_rejected(tmp_path: Path) -> None:
    credentials = resolve_ai_config(
        make_settings(
            tmp_path,
            ai_enabled=True,
            ai_provider="openai_compatible",
            ai_model="model",
            ai_base_url="https://user:pass@example.invalid/v1",
            ai_api_key="key",
        )
    )
    assert credentials.error == "credentials_in_base_url"

    invalid = resolve_ai_config(
        make_settings(
            tmp_path,
            ai_enabled=True,
            ai_provider="openai_compatible",
            ai_model="model",
            ai_base_url="not-a-url",
            ai_api_key="key",
        )
    )
    assert invalid.error == "invalid_base_url"


def test_invalid_ai_environment_values_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REPO_ATLAS_AI_ENABLED", "maybe")
    with pytest.raises(ValueError, match="REPO_ATLAS_AI_ENABLED"):
        build_settings(environment="test", log_level="WARNING", log_json=False)

    monkeypatch.setenv("REPO_ATLAS_AI_ENABLED", "false")
    monkeypatch.setenv("REPO_ATLAS_AI_TIMEOUT_SECONDS", "1")
    with pytest.raises(ValueError, match="REPO_ATLAS_AI_TIMEOUT_SECONDS"):
        build_settings(environment="test", log_level="WARNING", log_json=False)

    monkeypatch.setenv("REPO_ATLAS_AI_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("REPO_ATLAS_AI_TEMPERATURE", "2.0")
    with pytest.raises(ValueError, match="REPO_ATLAS_AI_TEMPERATURE"):
        build_settings(environment="test", log_level="WARNING", log_json=False)
