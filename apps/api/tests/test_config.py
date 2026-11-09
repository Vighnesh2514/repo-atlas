"""Configuration unit tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import build_settings


def test_overrides_are_honoured(tmp_path: Path) -> None:
    settings = build_settings(
        environment="test",
        log_level="debug",
        log_json=False,
        data_dir=tmp_path,
    )

    assert settings.environment == "test"
    assert settings.log_level == "DEBUG"
    assert settings.log_json is False
    assert settings.data_dir == tmp_path
    assert settings.database_path == tmp_path / "atlas.db"


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ValueError, match="REPO_ATLAS_LOG_LEVEL"):
        build_settings(log_level="chatty")


def test_environment_variables_are_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("REPO_ATLAS_ENV", "production")
    monkeypatch.setenv("REPO_ATLAS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REPO_ATLAS_LOG_JSON", "false")

    settings = build_settings()

    assert settings.environment == "production"
    assert settings.data_dir == tmp_path / "data"
    assert settings.log_json is False
    assert settings.is_production is True


def test_invalid_boolean_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPO_ATLAS_LOG_JSON", "maybe")

    with pytest.raises(ValueError, match="REPO_ATLAS_LOG_JSON"):
        build_settings()
