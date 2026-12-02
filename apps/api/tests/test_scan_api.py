"""Scanning, tree, search, file content and scan lifecycle."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.errors import AppError
from app.core.config import Settings
from app.indexer.service import ScanInProgress, is_scanning, start_scan
from tests.helpers import import_and_scan, wait_for_scan


def names(entries: list[dict[str, object]]) -> set[str]:
    return {str(entry["name"]) for entry in entries}


def test_scan_records_counts_and_status(client: TestClient, sample_repo: Path) -> None:
    repo = import_and_scan(client, sample_repo)

    detail = client.get(f"/api/v1/repos/{repo['id']}").json()
    assert detail["status"] == "ready"
    assert detail["file_count"] == 6
    assert detail["directory_count"] == 5
    assert detail["supported_file_count"] == 4
    assert detail["total_size_bytes"] > 0
    assert detail["last_indexed_at"]
    assert detail["index_generation"] == 1

    run = client.get(f"/api/v1/repos/{repo['id']}/scan").json()["run"]
    assert run["status"] == "completed"
    assert run["files_indexed"] == 6
    assert run["directories_seen"] == 6
    assert run["truncated"] is False


def test_tree_excludes_internal_and_secret_entries(client: TestClient, sample_repo: Path) -> None:
    repo = import_and_scan(client, sample_repo)

    tree = client.get(f"/api/v1/repos/{repo['id']}/tree").json()
    assert tree["path"] == ""
    assert tree["indexed"] is True

    entry_names = names(tree["entries"])
    assert {"src", "nested", "empty-dir", "README.md", "large.txt"} <= entry_names
    assert not {".git", "node_modules", ".env", "secrets.json", "id_rsa", "package-lock.json", "logo.png"} & entry_names
    # Regression: the root row has parent_path == '' and used to list itself.
    assert "sample-repo" not in entry_names

    directories = {entry["name"]: entry for entry in tree["entries"] if entry["type"] == "directory"}
    assert directories["src"]["child_count"] == 3
    assert directories["empty-dir"]["child_count"] == 0
    assert sum(1 for entry in tree["entries"] if entry["type"] == "directory") == 3


def test_tree_navigates_nested_directories(client: TestClient, sample_repo: Path) -> None:
    repo = import_and_scan(client, sample_repo)

    src = client.get(f"/api/v1/repos/{repo['id']}/tree", params={"path": "src"}).json()
    assert src["path"] == "src"
    assert names(src["entries"]) == {"app.ts", "util.py", "components"}

    deep = client.get(f"/api/v1/repos/{repo['id']}/tree", params={"path": "nested/deep"}).json()
    assert names(deep["entries"]) == {"leaf.ts"}

    empty = client.get(f"/api/v1/repos/{repo['id']}/tree", params={"path": "empty-dir"}).json()
    assert empty["entries"] == []


def test_tree_rejects_traversal(client: TestClient, sample_repo: Path) -> None:
    repo = import_and_scan(client, sample_repo)

    response = client.get(f"/api/v1/repos/{repo['id']}/tree", params={"path": "../outside"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "path_traversal"


def test_tree_unknown_directory_returns_404(client: TestClient, sample_repo: Path) -> None:
    repo = import_and_scan(client, sample_repo)

    response = client.get(f"/api/v1/repos/{repo['id']}/tree", params={"path": "does/not/exist"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "directory_not_found"


def test_file_content_and_metadata(client: TestClient, sample_repo: Path) -> None:
    repo = import_and_scan(client, sample_repo)

    response = client.get(
        f"/api/v1/repos/{repo['id']}/file", params={"path": "src/app.ts"}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["path"] == "src/app.ts"
    assert payload["language"] == "typescript"
    expected = (sample_repo / "src" / "app.ts").read_bytes().decode("utf-8")
    assert payload["content"] == expected
    assert payload["line_count"] == 1
    assert payload["size_bytes"] == len(expected.encode("utf-8"))


@pytest.mark.parametrize(
    "path",
    ["../outside.txt", "..\\outside.txt", "src/../../outside.txt", "/etc/passwd", "C:\\Windows\\win.ini"],
)
def test_file_content_rejects_traversal(
    client: TestClient, sample_repo: Path, path: str
) -> None:
    repo = import_and_scan(client, sample_repo)

    response = client.get(f"/api/v1/repos/{repo['id']}/file", params={"path": path})

    assert response.status_code == 400
    assert response.json()["error"]["code"] in {"path_traversal", "invalid_path"}


def test_file_content_rejects_unindexed_and_secret_files(
    client: TestClient, sample_repo: Path
) -> None:
    repo = import_and_scan(client, sample_repo)

    for path in ["src/missing.ts", ".env", "secrets.json", "id_rsa", "logo.png"]:
        response = client.get(f"/api/v1/repos/{repo['id']}/file", params={"path": path})
        assert response.status_code == 404, path
        assert response.json()["error"]["code"] == "file_not_found"


def test_search_is_case_insensitive_and_escaped(client: TestClient, sample_repo: Path) -> None:
    repo = import_and_scan(client, sample_repo)

    by_name = client.get(f"/api/v1/repos/{repo['id']}/search", params={"q": "button"}).json()
    assert by_name["total"] == 1
    assert by_name["results"][0]["path"] == "src/components/Button.tsx"

    by_path = client.get(f"/api/v1/repos/{repo['id']}/search", params={"q": "components"}).json()
    assert by_path["results"][0]["path"] == "src/components/Button.tsx"

    wildcard = client.get(f"/api/v1/repos/{repo['id']}/search", params={"q": "%"}).json()
    assert wildcard["total"] == 0


def test_scan_replaces_previous_snapshot(client: TestClient, sample_repo: Path) -> None:
    repo = import_and_scan(client, sample_repo)
    first = client.get(f"/api/v1/repos/{repo['id']}").json()

    assert client.post(f"/api/v1/repos/{repo['id']}/scan").status_code == 202
    wait_for_scan(client, repo["id"])

    second = client.get(f"/api/v1/repos/{repo['id']}").json()
    assert second["file_count"] == first["file_count"]
    assert second["index_generation"] == 2


def test_delete_cascades_index_data(
    client: TestClient, sample_repo: Path, settings: Settings
) -> None:
    repo = import_and_scan(client, sample_repo)

    assert client.delete(f"/api/v1/repos/{repo['id']}").status_code == 204

    with closing(sqlite3.connect(settings.database_path)) as connection:
        for table in ("files", "directories", "index_runs"):
            count = connection.execute(
                f"SELECT COUNT(*) FROM {table} WHERE repo_id = ?", (repo["id"],)
            ).fetchone()[0]
            assert count == 0, table


def test_scan_unknown_repository_returns_404(client: TestClient) -> None:
    assert client.post("/api/v1/repos/9999/scan").status_code == 404
    assert client.get("/api/v1/repos/9999/scan").status_code == 404
    assert client.get("/api/v1/repos/9999/tree").status_code == 404


def test_concurrent_scan_is_rejected(
    client: TestClient, sample_repo: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = client.post("/api/v1/repos", json={"path": str(sample_repo)}).json()

    started = threading.Event()
    release = threading.Event()

    def blocking_run(
        repo_id: int, run_id: int, scan_settings: Settings, cancellation
    ) -> None:
        started.set()
        release.wait(5)

    monkeypatch.setattr("app.indexer.service._run_scan", blocking_run)

    run_id = start_scan(repo["id"], settings)
    assert run_id > 0
    assert started.wait(2)

    with pytest.raises(ScanInProgress):
        start_scan(repo["id"], settings)

    release.set()
    deadline = time.monotonic() + 3
    while is_scanning(repo["id"]) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert is_scanning(repo["id"]) is False


def test_large_file_metadata_is_stored_but_read_is_rejected(
    small_client: TestClient, sample_repo: Path
) -> None:
    repo = import_and_scan(small_client, sample_repo)

    tree = small_client.get(f"/api/v1/repos/{repo['id']}/tree").json()
    large = next(entry for entry in tree["entries"] if entry["name"] == "large.txt")
    assert large["skip_reason"] == "too_large"

    response = small_client.get(
        f"/api/v1/repos/{repo['id']}/file", params={"path": "large.txt"}
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"


def test_sensitive_content_is_refused(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "sensitive-repo"
    root.mkdir()
    (root / "notes.txt").write_text(
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n", encoding="utf-8"
    )

    repo = import_and_scan(client, root)

    response = client.get(
        f"/api/v1/repos/{repo['id']}/file", params={"path": "notes.txt"}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "sensitive_file"


def test_scan_status_before_any_scan_is_null(client: TestClient, sample_repo: Path) -> None:
    repo = client.post("/api/v1/repos", json={"path": str(sample_repo)}).json()

    assert client.get(f"/api/v1/repos/{repo['id']}/scan").json() == {"run": None}


def test_tree_before_scan_is_empty(client: TestClient, sample_repo: Path) -> None:
    repo = client.post("/api/v1/repos", json={"path": str(sample_repo)}).json()

    tree = client.get(f"/api/v1/repos/{repo['id']}/tree").json()
    assert tree["indexed"] is False
    assert tree["entries"] == []
