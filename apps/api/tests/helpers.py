"""Test helpers shared by API-level tests."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient


def make_directory_link(link: Path, target: Path) -> None:
    """Create a directory symlink, falling back to a Windows junction.

    Junctions do not require Developer Mode, so the escape tests run on a stock
    Windows machine instead of being skipped.
    """
    try:
        link.symlink_to(target, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass

    if os.name == "nt":
        completed = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode == 0:
            return

    import pytest

    pytest.skip("could not create a symlink or junction")


def wait_for_scan(client: TestClient, repo_id: int, timeout: float = 30.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
        if payload is not None and payload["status"] in {"completed", "failed"}:
            return payload
        time.sleep(0.02)
    raise AssertionError(f"scan for repo {repo_id} did not finish within {timeout}s")


def import_and_scan(client: TestClient, repo_path: Path) -> dict[str, object]:
    response = client.post("/api/v1/repos", json={"path": str(repo_path)})
    assert response.status_code == 201, response.text
    repo = response.json()
    scan = client.post(f"/api/v1/repos/{repo['id']}/scan")
    assert scan.status_code == 202, scan.text
    run = wait_for_scan(client, repo["id"])
    assert run["status"] == "completed", run
    return repo
