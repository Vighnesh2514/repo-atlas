"""Concurrent hashing must preserve the exact change-detection semantics."""

from __future__ import annotations

import os
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import connect
from app.indexer import change_detection as change_detection_module
from app.indexer import intelligence as intelligence_module
from tests.helpers import import_and_scan
from tests.test_incremental_indexing import file_rows, rescan


def build_wide_repo(root: Path, count: int = 40) -> None:
    (root / "pkg").mkdir(parents=True)
    for index in range(count):
        (root / "pkg" / f"f{index:02d}.py").write_text(
            f"def func_{index}(value):\n    return value + {index}\n",
            encoding="utf-8",
        )


@pytest.fixture
def wide_repo(client: TestClient, tmp_path: Path, settings: Settings):
    root = tmp_path / "wide-repo"
    build_wide_repo(root)
    repo = import_and_scan(client, root)
    return client, int(repo["id"]), root, settings


@pytest.fixture
def parsed_paths(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    original = intelligence_module._parse_file

    def spy(connection, **kwargs):
        calls.append(str(kwargs["row"]["rel_path"]))
        return original(connection, **kwargs)

    monkeypatch.setattr(intelligence_module, "_parse_file", spy)
    return calls


def test_concurrent_hashing_detects_same_size_restored_mtime_edits(
    wide_repo, parsed_paths: list[str]
) -> None:
    client, repo_id, root, settings = wide_repo
    before = file_rows(settings, repo_id)
    target = root / "pkg" / "f00.py"
    stored_mtime = int(before["pkg/f00.py"]["mtime_ns"])

    # Same byte length, changed content, timestamp restored.
    target.write_text("def func_0(value):\n    return value - 0\n", encoding="utf-8")
    os.utime(target, ns=(stored_mtime, stored_mtime))
    assert target.stat().st_size == before["pkg/f00.py"]["size_bytes"]
    assert target.stat().st_mtime_ns == stored_mtime

    other = root / "pkg" / "f39.py"
    other.write_text("def func_39(value):\n    return value - 39\n", encoding="utf-8")
    parsed_paths.clear()

    rescan(client, repo_id)

    assert sorted(parsed_paths) == ["pkg/f00.py", "pkg/f39.py"]
    after = file_rows(settings, repo_id)
    assert after["pkg/f00.py"]["content_hash"] != before["pkg/f00.py"]["content_hash"]
    assert int(after["pkg/f00.py"]["id"]) == int(before["pkg/f00.py"]["id"])


def test_concurrent_hashing_keeps_unreadable_files_and_removes_deleted_ones(
    wide_repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = wide_repo
    before = file_rows(settings, repo_id)
    unreadable_path = "pkg/f10.py"
    original_hash = change_detection_module.hash_file

    def flaky_hash(path: Path) -> str:
        if Path(path).name == "f10.py":
            raise OSError("simulated unreadable file")
        return original_hash(path)

    monkeypatch.setattr(change_detection_module, "hash_file", flaky_hash)
    (root / "pkg" / "f20.py").unlink()

    rescan(client, repo_id)

    after = file_rows(settings, repo_id)
    # Unreadable is not deleted, and its previous hash is retained.
    assert unreadable_path in after
    assert after[unreadable_path]["content_hash"] == before[unreadable_path]["content_hash"]
    # Deleted is genuinely deleted.
    assert "pkg/f20.py" not in after
    assert len(after) == len(before) - 1


def test_concurrent_hashing_is_deterministic_across_repeated_scans(
    wide_repo,
) -> None:
    client, repo_id, _root, settings = wide_repo

    rescan(client, repo_id)
    first = {
        path: row["content_hash"] for path, row in file_rows(settings, repo_id).items()
    }
    rescan(client, repo_id)
    second = {
        path: row["content_hash"] for path, row in file_rows(settings, repo_id).items()
    }

    assert first == second
    with closing(connect(settings.database_path)) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
