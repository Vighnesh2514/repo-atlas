"""Shared fixtures. Every test gets an isolated SQLite file in a temp directory."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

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
def small_settings(tmp_path) -> Settings:
    """Scan limits small enough to exercise caps in a few files."""
    return build_settings(
        environment="test",
        log_level="WARNING",
        log_json=False,
        data_dir=tmp_path / "data",
        max_file_bytes=1024,
        max_files=20,
        max_depth=8,
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def small_client(small_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(small_settings)) as test_client:
        yield test_client


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    """A small repository covering every Phase 2 exclusion rule."""
    root = tmp_path / "sample-repo"
    (root / "src" / "components").mkdir(parents=True)
    (root / "src" / "app.ts").write_text("export const app = 1;\n", encoding="utf-8")
    (root / "src" / "util.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "src" / "components" / "Button.tsx").write_text(
        "export function Button() {\n  return null;\n}\n", encoding="utf-8"
    )
    (root / "README.md").write_text("# Sample repository\n", encoding="utf-8")
    (root / "empty-dir").mkdir()
    (root / "nested" / "deep").mkdir(parents=True)
    (root / "nested" / "deep" / "leaf.ts").write_text("export {};\n", encoding="utf-8")

    (root / "node_modules" / "pkg").mkdir(parents=True)
    (root / "node_modules" / "pkg" / "index.js").write_text("module.exports = {};\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")

    (root / ".env").write_text("API_KEY=super-secret\n", encoding="utf-8")
    (root / "secrets.json").write_text('{"token": "abc"}\n', encoding="utf-8")
    (root / "id_rsa").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n", encoding="utf-8")
    (root / "package-lock.json").write_text("{}\n", encoding="utf-8")

    (root / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00")
    (root / "large.txt").write_text("x" * 4096, encoding="utf-8")

    return root
