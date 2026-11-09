"""Repository registration, listing and deletion."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

REPO_FIELDS = {
    "id",
    "name",
    "root_path",
    "is_git",
    "git_branch",
    "status",
    "created_at",
    "last_indexed_at",
    "index_generation",
    "file_count",
    "directory_count",
    "supported_file_count",
    "total_size_bytes",
    "symbol_count",
    "import_count",
    "dependency_count",
}


def test_import_valid_repository(client: TestClient, sample_repo: Path) -> None:
    response = client.post("/api/v1/repos", json={"path": str(sample_repo)})

    assert response.status_code == 201
    repo = response.json()
    assert set(repo) == REPO_FIELDS
    assert repo["name"] == "sample-repo"
    assert repo["root_path"] == str(sample_repo.resolve())
    assert repo["is_git"] is True
    assert repo["status"] == "new"
    assert repo["file_count"] == 0
    assert repo["directory_count"] == 0


def test_import_rejects_relative_path(client: TestClient) -> None:
    response = client.post("/api/v1/repos", json={"path": "relative/folder"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_path"


def test_import_rejects_missing_path(client: TestClient, tmp_path: Path) -> None:
    response = client.post("/api/v1/repos", json={"path": str(tmp_path / "missing")})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "path_not_found"


def test_import_rejects_file_path(client: TestClient, tmp_path: Path) -> None:
    file_path = tmp_path / "file.txt"
    file_path.write_text("x", encoding="utf-8")

    response = client.post("/api/v1/repos", json={"path": str(file_path)})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "not_a_directory"


def test_import_rejects_empty_path(client: TestClient) -> None:
    response = client.post("/api/v1/repos", json={"path": ""})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_duplicate_registration_is_rejected(client: TestClient, sample_repo: Path) -> None:
    first = client.post("/api/v1/repos", json={"path": str(sample_repo)})
    assert first.status_code == 201

    second = client.post("/api/v1/repos", json={"path": str(sample_repo)})

    assert second.status_code == 409
    error = second.json()["error"]
    assert error["code"] == "repository_exists"
    assert error["details"]["repository_id"] == first.json()["id"]


def test_duplicate_detection_is_case_insensitive(client: TestClient, sample_repo: Path) -> None:
    first = client.post("/api/v1/repos", json={"path": str(sample_repo)})
    assert first.status_code == 201

    second = client.post("/api/v1/repos", json={"path": str(sample_repo).upper()})

    assert second.status_code == 409
    assert second.json()["error"]["code"] == "repository_exists"


def test_list_and_get_repository(client: TestClient, sample_repo: Path) -> None:
    created = client.post("/api/v1/repos", json={"path": str(sample_repo)}).json()

    listing = client.get("/api/v1/repos")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["repositories"][0]["id"] == created["id"]

    detail = client.get(f"/api/v1/repos/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["root_path"] == created["root_path"]


def test_unknown_repository_returns_404(client: TestClient) -> None:
    response = client.get("/api/v1/repos/9999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "repository_not_found"


def test_delete_repository(client: TestClient, sample_repo: Path) -> None:
    created = client.post("/api/v1/repos", json={"path": str(sample_repo)}).json()

    deleted = client.delete(f"/api/v1/repos/{created['id']}")
    assert deleted.status_code == 204
    assert deleted.content == b""

    assert client.get(f"/api/v1/repos/{created['id']}").status_code == 404
    assert client.delete(f"/api/v1/repos/{created['id']}").status_code == 404
    assert client.get("/api/v1/repos").json()["total"] == 0


def test_import_permission_denied_is_reported(
    client: TestClient, tmp_path: Path, monkeypatch
) -> None:
    directory = tmp_path / "locked"
    directory.mkdir()

    def denied(_path):
        raise PermissionError("denied")

    monkeypatch.setattr("app.core.paths.os.scandir", denied)

    response = client.post("/api/v1/repos", json={"path": str(directory)})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"


def test_import_error_does_not_leak_internal_paths(client: TestClient) -> None:
    response = client.post("/api/v1/repos", json={"path": "C:\\definitely\\missing\\repo-atlas-test"})

    body = response.text
    assert "Traceback" not in body
    assert "site-packages" not in body
