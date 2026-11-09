"""Directory picker endpoints."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def test_roots_are_listed(client: TestClient) -> None:
    response = client.get("/api/v1/fs/roots")

    assert response.status_code == 200
    payload = response.json()
    assert payload["home"]
    assert isinstance(payload["roots"], list)
    if os.name == "nt":
        assert any(root["path"].endswith(":\\") for root in payload["roots"])


def test_directory_listing_hides_excluded_and_secret_dirs(
    client: TestClient, tmp_path: Path
) -> None:
    base = tmp_path / "browse"
    base.mkdir()
    (base / "alpha").mkdir()
    (base / "zeta").mkdir()
    (base / "node_modules").mkdir()
    (base / ".ssh").mkdir()
    (base / "file.txt").write_text("x", encoding="utf-8")

    response = client.get("/api/v1/fs/directories", params={"path": str(base)})

    assert response.status_code == 200
    payload = response.json()
    assert [entry["name"] for entry in payload["directories"]] == ["alpha", "zeta"]
    assert payload["parent"] == str(base.parent)
    assert payload["truncated"] is False


def test_directory_listing_rejects_relative_path(client: TestClient) -> None:
    response = client.get("/api/v1/fs/directories", params={"path": "relative"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_path"


def test_directory_listing_missing_path(client: TestClient, tmp_path: Path) -> None:
    response = client.get(
        "/api/v1/fs/directories", params={"path": str(tmp_path / "missing")}
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "path_not_found"


@pytest.mark.skipif(os.name != "nt", reason="UNC paths are Windows-specific")
def test_directory_listing_rejects_unc_path(client: TestClient) -> None:
    response = client.get(
        "/api/v1/fs/directories", params={"path": "\\\\server\\share\\folder"}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "network_path_unsupported"
