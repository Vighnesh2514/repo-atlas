"""Shared fixtures. Every test gets an isolated SQLite file in a temp directory."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings, build_settings
from app.main import create_app


@pytest.fixture
def settings(tmp_path) -> Settings:
    return build_settings(
        environment="test",
        log_level="WARNING",
        log_json=False,
        data_dir=tmp_path / "data",
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
