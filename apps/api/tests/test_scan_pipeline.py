"""End-to-end scan pipeline: discovery, staging, atomic publication, failures."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import connect
from app.indexer import intelligence as intelligence_module
from app.indexer import publication as publication_module
from app.indexer import service as service_module
from app.indexer.scanner import ScanLimits as RealScanLimits
from tests.helpers import import_and_scan
from tests.test_incremental_indexing import (
    file_rows,
    import_edges,
    query,
    rescan,
    symbol_names,
    wait_until_idle,
)
from tests.test_publication import assert_integrity


@pytest.fixture
def parsed_paths(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    original = intelligence_module._parse_file

    def spy(connection, **kwargs):
        calls.append(str(kwargs["row"]["rel_path"]))
        return original(connection, **kwargs)

    monkeypatch.setattr(intelligence_module, "_parse_file", spy)
    return calls


def generation(settings: Settings, repo_id: int) -> int:
    return int(
        query(settings, "SELECT index_generation FROM repos WHERE id = ?", (repo_id,))[0][
            "index_generation"
        ]
    )


def status_of(settings: Settings, repo_id: int) -> str:
    return str(query(settings, "SELECT status FROM repos WHERE id = ?", (repo_id,))[0]["status"])


def staging_leftovers(settings: Settings) -> list[Path]:
    if not settings.staging_dir.is_dir():
        return []
    return sorted(settings.staging_dir.glob("*.staging.db*"))


def assert_snapshot_unchanged(settings: Settings, repo_id: int, before_rows, before_generation) -> None:
    assert file_rows(settings, repo_id) == before_rows
    assert generation(settings, repo_id) == before_generation


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


# --------------------------------------------------------------------- successes


def test_initial_scan_then_unchanged_rescan(client: TestClient, sample_repo: Path, settings: Settings) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    before = file_rows(settings, repo_id)

    rescan(client, repo_id)

    unchanged = int(
        query(settings, "SELECT files_unchanged FROM index_runs WHERE repo_id = ? ORDER BY id DESC LIMIT 1", (repo_id,))[0][
            "files_unchanged"
        ]
    )
    assert unchanged == len(before) == 6
    assert {path: row["id"] for path, row in file_rows(settings, repo_id).items()} == {
        path: row["id"] for path, row in before.items()
    }
    assert generation(settings, repo_id) == 2


def test_multiple_modifications(
    client: TestClient, sample_repo: Path, settings: Settings, parsed_paths: list[str]
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    parsed_paths.clear()

    (sample_repo / "src" / "util.py").write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")
    (sample_repo / "src" / "app.ts").write_text("export const version = 2;\n", encoding="utf-8")
    rescan(client, repo_id)

    assert sorted(parsed_paths) == ["src/app.ts", "src/util.py"]
    assert symbol_names(settings, repo_id, "src/util.py") == ["sub"]
    assert symbol_names(settings, repo_id, "src/app.ts") == ["version"]


def test_config_only_change_reresolves_unchanged_importer(
    client: TestClient, tmp_path: Path, settings: Settings, parsed_paths: list[str]
) -> None:
    root = tmp_path / "config-repo"
    write(
        root,
        "src/tsconfig.json",
        json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["old/*"]}}}),
    )
    write(root, "src/a.ts", 'import { util } from "@lib/util";\nexport const a = util;\n')
    write(root, "src/old/util.ts", "export const util = 1;\n")
    write(root, "src/new/util.ts", "export const util = 2;\n")
    repo_id = int(import_and_scan(client, root)["id"])

    resolved_before = import_edges(settings, repo_id, "src/a.ts")
    assert [row["status"] for row in resolved_before] == ["resolved"]
    old_target = int(resolved_before[0]["dst_file_id"])
    before_ids = file_rows(settings, repo_id)
    parsed_paths.clear()

    write(
        root,
        "src/tsconfig.json",
        json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["new/*"]}}}),
    )
    rescan(client, repo_id)

    assert "src/a.ts" not in parsed_paths
    edges = import_edges(settings, repo_id, "src/a.ts")
    assert len(edges) == 1
    assert edges[0]["status"] == "resolved"
    new_target = int(edges[0]["dst_file_id"])
    assert new_target == int(before_ids["src/new/util.ts"]["id"])
    assert new_target != old_target
    assert file_rows(settings, repo_id)["src/a.ts"]["id"] == before_ids["src/a.ts"]["id"]


def test_unchanged_file_set_does_not_reresolve(
    client: TestClient, sample_repo: Path, settings: Settings
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    before = [
        tuple(row) for row in query(settings, "SELECT id FROM edges WHERE repo_id = ? ORDER BY id", (repo_id,))
    ]

    (sample_repo / "src" / "util.py").write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")
    rescan(client, repo_id)

    after = [
        tuple(row) for row in query(settings, "SELECT id FROM edges WHERE repo_id = ? ORDER BY id", (repo_id,))
    ]
    assert after == before


def test_truncated_rescan_does_not_delete_unseen_files(
    client: TestClient, sample_repo: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    before = file_rows(settings, repo_id)
    before_dirs = int(
        query(settings, "SELECT directory_count FROM repos WHERE id = ?", (repo_id,))[0]["directory_count"]
    )

    def limited(**kwargs):
        return RealScanLimits(**{**kwargs, "max_files": 2})

    monkeypatch.setattr(service_module, "ScanLimits", limited)
    run = rescan(client, repo_id)

    assert bool(run["truncated"]) is True
    assert set(file_rows(settings, repo_id)) == set(before)
    assert int(query(settings, "SELECT file_count FROM repos WHERE id = ?", (repo_id,))[0]["file_count"]) == 6
    assert (
        int(query(settings, "SELECT directory_count FROM repos WHERE id = ?", (repo_id,))[0]["directory_count"])
        == before_dirs
    )


def test_empty_repository_publishes(client: TestClient, tmp_path: Path, settings: Settings) -> None:
    root = tmp_path / "empty-repo"
    root.mkdir()
    repo_id = int(import_and_scan(client, root)["id"])

    row = query(
        settings,
        "SELECT status, file_count, directory_count, index_generation FROM repos WHERE id = ?",
        (repo_id,),
    )[0]
    assert row["status"] == "ready"
    assert int(row["file_count"]) == 0
    assert int(row["directory_count"]) == 0
    assert int(row["index_generation"]) == 1

    with closing(connect(settings.database_path)) as connection:
        assert_integrity(connection)


def test_unsupported_files_keep_their_status_and_hash(
    client: TestClient, sample_repo: Path, settings: Settings
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    rows = file_rows(settings, repo_id)

    assert rows["README.md"]["parse_status"] == "skipped"
    assert rows["README.md"]["skip_reason"] == "unsupported"
    assert rows["large.txt"]["parse_status"] == "skipped"
    assert rows["README.md"]["content_hash"]


# --------------------------------------------------------------------- failures


def test_failure_during_staging_preserves_snapshot_and_cleans_staging(
    client: TestClient, sample_repo: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    before_rows = file_rows(settings, repo_id)
    before_generation = generation(settings, repo_id)
    before_symbols = symbol_names(settings, repo_id, "src/util.py")

    (sample_repo / "src" / "util.py").write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")

    def boom(*args, **kwargs):
        raise RuntimeError("staging failure")

    monkeypatch.setattr(service_module, "run_intelligence", boom)
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    assert response.status_code == 202
    run_id = response.json()["run_id"]
    wait_until_idle(repo_id)

    run = query(settings, "SELECT status FROM index_runs WHERE id = ?", (run_id,))[0]
    assert run["status"] == "failed"
    assert_snapshot_unchanged(settings, repo_id, before_rows, before_generation)
    assert symbol_names(settings, repo_id, "src/util.py") == before_symbols
    assert status_of(settings, repo_id) == "ready"
    assert staging_leftovers(settings) == []


def test_failure_during_publication_preserves_snapshot(
    client: TestClient, sample_repo: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    before_rows = file_rows(settings, repo_id)
    before_generation = generation(settings, repo_id)

    (sample_repo / "src" / "util.py").write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")

    def boom(*args, **kwargs):
        raise RuntimeError("publication failure")

    monkeypatch.setattr(publication_module, "_insert_edges", boom)
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    run_id = response.json()["run_id"]
    wait_until_idle(repo_id)

    assert query(settings, "SELECT status FROM index_runs WHERE id = ?", (run_id,))[0]["status"] == "failed"
    assert_snapshot_unchanged(settings, repo_id, before_rows, before_generation)
    assert status_of(settings, repo_id) == "ready"
    assert staging_leftovers(settings) == []
    with closing(connect(settings.database_path)) as connection:
        assert_integrity(connection)


def test_repository_deleted_during_staging_aborts_safely(
    client: TestClient, sample_repo: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    original = service_module._stage_directories

    def delete_after_staging(staged, repo, directories, connection, unreadable_paths, *, keep_all=False):
        original(staged, repo, directories, connection, unreadable_paths, keep_all=keep_all)
        connection.execute("DELETE FROM repos WHERE id = ?", (repo,))
        connection.commit()

    monkeypatch.setattr(service_module, "_stage_directories", delete_after_staging)
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    assert response.status_code == 202
    wait_until_idle(repo_id)

    assert client.get(f"/api/v1/repos/{repo_id}").status_code == 404
    assert staging_leftovers(settings) == []


def test_generation_conflict_leaves_newer_state_untouched(
    client: TestClient, sample_repo: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    before_rows = file_rows(settings, repo_id)
    baseline = generation(settings, repo_id)
    original = service_module._stage_directories

    def newer_publication(staged, repo, directories, connection, unreadable_paths, *, keep_all=False):
        original(staged, repo, directories, connection, unreadable_paths, keep_all=keep_all)
        connection.execute(
            "UPDATE repos SET index_generation = index_generation + 1, status = 'ready' WHERE id = ?",
            (repo,),
        )
        connection.commit()

    (sample_repo / "src" / "util.py").write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")
    monkeypatch.setattr(service_module, "_stage_directories", newer_publication)
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    run_id = response.json()["run_id"]
    wait_until_idle(repo_id)

    assert query(settings, "SELECT status FROM index_runs WHERE id = ?", (run_id,))[0]["status"] == "failed"
    assert generation(settings, repo_id) == baseline + 1
    assert status_of(settings, repo_id) == "ready"
    assert file_rows(settings, repo_id) == before_rows


# ------------------------------------------------------------------ reconciliation


def test_startup_reconcile_keeps_ready_when_a_snapshot_exists(
    client: TestClient, sample_repo: Path, settings: Settings
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    with closing(connect(settings.database_path)) as connection:
        connection.execute(
            "INSERT INTO index_runs (repo_id, status, trigger) VALUES (?, 'running', 'manual')",
            (repo_id,),
        )
        connection.execute("UPDATE repos SET status = 'indexing' WHERE id = ?", (repo_id,))
        connection.commit()

        recovered = service_module.reconcile_interrupted_scans(connection)

    assert recovered == 1
    assert status_of(settings, repo_id) == "ready"


def test_startup_reconcile_marks_error_without_a_snapshot(settings: Settings) -> None:
    with closing(connect(settings.database_path)) as connection:
        from app.db.connection import apply_migrations

        apply_migrations(connection, settings.migrations_dir)
        cursor = connection.execute(
            "INSERT INTO repos (name, root_path, status) VALUES ('bare', 'C:/bare', 'indexing')"
        )
        repo_id = int(cursor.lastrowid)
        connection.commit()
        service_module.reconcile_interrupted_scans(connection)
        row = connection.execute("SELECT status FROM repos WHERE id = ?", (repo_id,)).fetchone()
    assert row["status"] == "error"


# ------------------------------------------------------------------ consistency


def test_changes_keep_directories_aggregates_and_integrity(
    client: TestClient, sample_repo: Path, settings: Settings
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    (sample_repo / "src" / "components" / "Button.tsx").unlink()
    (sample_repo / "src" / "components").rmdir()
    write(sample_repo, "src/fresh.ts", "export const fresh = 1;\n")
    rescan(client, repo_id)

    with closing(connect(settings.database_path)) as connection:
        repo = connection.execute(
            """
            SELECT file_count, directory_count, supported_file_count, total_size_bytes,
                   symbol_count, import_count, dependency_count
            FROM repos WHERE id = ?
            """,
            (repo_id,),
        ).fetchone()
        files = connection.execute(
            "SELECT COUNT(*) FROM files WHERE repo_id = ?", (repo_id,)
        ).fetchone()[0]
        directories = connection.execute(
            "SELECT COUNT(*) FROM directories WHERE repo_id = ? AND rel_path <> ''", (repo_id,)
        ).fetchone()[0]
        assert int(repo["file_count"]) == int(files) == 6
        assert int(repo["directory_count"]) == int(directories)
        assert "src/components" not in {
            row["rel_path"]
            for row in connection.execute("SELECT rel_path FROM directories WHERE repo_id = ?", (repo_id,))
        }
        assert_integrity(connection)
