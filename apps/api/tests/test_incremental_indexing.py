"""Incremental indexing: only changed files are parsed, and derived data stays consistent."""

from __future__ import annotations

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import connect
from app.indexer import intelligence as intelligence_module
from app.indexer import scanner as scanner_module
from app.indexer import service as service_module
from app.indexer.change_detection import ObservedFile, observe_file
from app.indexer.chunks import hash_source
from tests.helpers import import_and_scan, wait_for_scan


class SimulatedCrash(BaseException):
    """Bypasses the worker's ``except Exception`` to mimic a process stopping mid-scan."""


from app.indexer import publication as publication_module

run_intelligence_original = service_module.run_intelligence


def rescan(client: TestClient, repo_id: int) -> dict[str, object]:
    # The worker releases the in-process scan lock just after the run reports
    # completed, so an immediate rescan can briefly see 409.
    deadline = time.monotonic() + 5
    while True:
        response = client.post(f"/api/v1/repos/{repo_id}/scan")
        if response.status_code == 202 or time.monotonic() > deadline:
            break
        assert response.status_code == 409, response.text
        time.sleep(0.01)
    assert response.status_code == 202, response.text
    run = wait_for_scan(client, repo_id)
    assert run["status"] == "completed", run
    return run


def wait_until_idle(repo_id: int, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while service_module.is_scanning(repo_id):
        if time.monotonic() > deadline:
            raise AssertionError("scan did not finish")
        time.sleep(0.02)


def query(settings: Settings, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
    with closing(connect(settings.database_path)) as connection:
        return connection.execute(sql, params).fetchall()


def file_rows(settings: Settings, repo_id: int) -> dict[str, sqlite3.Row]:
    rows = query(settings, "SELECT * FROM files WHERE repo_id = ?", (repo_id,))
    return {str(row["rel_path"]): row for row in rows}


def symbol_names(settings: Settings, repo_id: int, rel_path: str) -> list[str]:
    rows = query(
        settings,
        """
        SELECT s.name FROM symbols s JOIN files f ON f.id = s.file_id
        WHERE f.repo_id = ? AND f.rel_path = ? ORDER BY s.name
        """,
        (repo_id, rel_path),
    )
    return [str(row["name"]) for row in rows]


def symbol_ids(settings: Settings, repo_id: int, rel_path: str) -> list[int]:
    rows = query(
        settings,
        """
        SELECT s.id FROM symbols s JOIN files f ON f.id = s.file_id
        WHERE f.repo_id = ? AND f.rel_path = ? ORDER BY s.id
        """,
        (repo_id, rel_path),
    )
    return [int(row["id"]) for row in rows]


def import_edges(settings: Settings, repo_id: int, rel_path: str) -> list[sqlite3.Row]:
    return query(
        settings,
        """
        SELECT e.status, e.dst_file_id, e.target_specifier FROM edges e
        JOIN files f ON f.id = e.src_file_id
        WHERE f.repo_id = ? AND f.rel_path = ?
        """,
        (repo_id, rel_path),
    )


def orphan_counts(settings: Settings) -> dict[str, int]:
    checks = {
        "symbols": "SELECT COUNT(*) FROM symbols WHERE file_id NOT IN (SELECT id FROM files)",
        "edges": "SELECT COUNT(*) FROM edges WHERE src_file_id NOT IN (SELECT id FROM files)",
        "chunks": "SELECT COUNT(*) FROM code_chunks WHERE file_id NOT IN (SELECT id FROM files)",
    }
    return {name: int(query(settings, sql)[0][0]) for name, sql in checks.items()}


@pytest.fixture
def parsed_paths(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    original = intelligence_module._parse_file

    def spy(connection, **kwargs):
        calls.append(str(kwargs["row"]["rel_path"]))
        return original(connection, **kwargs)

    monkeypatch.setattr(intelligence_module, "_parse_file", spy)
    return calls


@pytest.fixture
def indexed(client: TestClient, sample_repo: Path, settings: Settings) -> dict[str, object]:
    repo = import_and_scan(client, sample_repo)
    return {"repo": repo, "root": sample_repo, "settings": settings, "client": client}


def test_initial_scan_inserts_and_parses_every_discovered_file(
    client: TestClient, sample_repo: Path, settings: Settings, parsed_paths: list[str]
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])

    rows = file_rows(settings, repo_id)
    assert set(rows) == {
        "src/app.ts",
        "src/util.py",
        "src/components/Button.tsx",
        "README.md",
        "large.txt",
        "nested/deep/leaf.ts",
    }
    assert sorted(parsed_paths) == sorted(
        ["src/app.ts", "src/util.py", "src/components/Button.tsx", "nested/deep/leaf.ts"]
    )
    assert symbol_names(settings, repo_id, "src/util.py") == ["add"]


def test_unsupported_readable_files_retain_a_valid_content_hash(
    indexed: dict[str, object], sample_repo: Path, settings: Settings
) -> None:
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    rows = file_rows(settings, repo_id)

    readme = rows["README.md"]
    assert readme["parse_status"] == "skipped"
    assert readme["content_hash"] == hash_source((sample_repo / "README.md").read_bytes())
    assert rows["large.txt"]["content_hash"] == hash_source((sample_repo / "large.txt").read_bytes())


def test_unchanged_rescan_does_not_reparse_or_rewrite_rows(
    indexed: dict[str, object], parsed_paths: list[str]
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    before = file_rows(settings, repo_id)
    util_symbols = symbol_ids(settings, repo_id, "src/util.py")
    parsed_paths.clear()

    run = rescan(client, repo_id)

    assert parsed_paths == []
    after = file_rows(settings, repo_id)
    assert {path: row["id"] for path, row in after.items()} == {
        path: row["id"] for path, row in before.items()
    }
    assert {path: row["index_run_id"] for path, row in after.items()} == {
        path: row["index_run_id"] for path, row in before.items()
    }
    assert symbol_ids(settings, repo_id, "src/util.py") == util_symbols
    run_rows = query(settings, "SELECT files_unchanged FROM index_runs WHERE id = ?", (run["id"],))
    assert int(run_rows[0]["files_unchanged"]) == 6


def test_one_modified_file_is_reparsed_while_others_are_preserved(
    indexed: dict[str, object], parsed_paths: list[str]
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    root: Path = indexed["root"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    app_ids = symbol_ids(settings, repo_id, "src/app.ts")
    parsed_paths.clear()

    (root / "src" / "util.py").write_text(
        "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n", encoding="utf-8"
    )
    rescan(client, repo_id)

    assert parsed_paths == ["src/util.py"]
    assert symbol_names(settings, repo_id, "src/util.py") == ["add", "mul"]
    assert symbol_ids(settings, repo_id, "src/app.ts") == app_ids


def test_new_file_is_inserted_and_parsed(
    indexed: dict[str, object], parsed_paths: list[str]
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    root: Path = indexed["root"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    parsed_paths.clear()

    (root / "src" / "extra.ts").write_bytes(b"export const extra = 2;\n")
    rescan(client, repo_id)

    assert parsed_paths == ["src/extra.ts"]
    rows = file_rows(settings, repo_id)
    assert "src/extra.ts" in rows
    assert rows["src/extra.ts"]["content_hash"] == hash_source(b"export const extra = 2;\n")
    assert symbol_names(settings, repo_id, "src/extra.ts") == ["extra"]


def test_deleted_file_removes_its_records_and_leaves_importers_intact(
    client: TestClient, sample_repo: Path, settings: Settings, parsed_paths: list[str]
) -> None:
    (sample_repo / "src" / "base.ts").write_text("export const base = 1;\n", encoding="utf-8")
    (sample_repo / "src" / "consumer.ts").write_text(
        'import { base } from "./base";\nexport const value = base;\n', encoding="utf-8"
    )
    repo = import_and_scan(client, sample_repo)
    repo_id = int(repo["id"])
    resolved = import_edges(settings, repo_id, "src/consumer.ts")
    assert [row["status"] for row in resolved] == ["resolved"]
    parsed_paths.clear()

    (sample_repo / "src" / "base.ts").unlink()
    rescan(client, repo_id)

    assert "src/base.ts" not in file_rows(settings, repo_id)
    assert symbol_names(settings, repo_id, "src/base.ts") == []
    assert parsed_paths == []
    consumer_edges = import_edges(settings, repo_id, "src/consumer.ts")
    assert len(consumer_edges) == 1
    assert consumer_edges[0]["status"] != "resolved"
    assert consumer_edges[0]["dst_file_id"] is None
    assert consumer_edges[0]["target_specifier"] == "./base"
    assert orphan_counts(settings) == {"symbols": 0, "edges": 0, "chunks": 0}


def test_restoring_a_missing_import_target_resolves_the_importer_again(
    client: TestClient, sample_repo: Path, settings: Settings, parsed_paths: list[str]
) -> None:
    (sample_repo / "src" / "base.ts").write_text("export const base = 1;\n", encoding="utf-8")
    (sample_repo / "src" / "consumer.ts").write_text(
        'import { base } from "./base";\nexport const value = base;\n', encoding="utf-8"
    )
    repo = import_and_scan(client, sample_repo)
    repo_id = int(repo["id"])
    (sample_repo / "src" / "base.ts").unlink()
    rescan(client, repo_id)
    parsed_paths.clear()

    (sample_repo / "src" / "base.ts").write_text("export const base = 2;\n", encoding="utf-8")
    rescan(client, repo_id)

    base_id = int(file_rows(settings, repo_id)["src/base.ts"]["id"])
    edges = import_edges(settings, repo_id, "src/consumer.ts")
    assert [(row["status"], row["dst_file_id"]) for row in edges] == [("resolved", base_id)]
    assert parsed_paths == ["src/base.ts"]


def test_same_size_content_edit_is_detected(
    indexed: dict[str, object], parsed_paths: list[str]
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    root: Path = indexed["root"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    parsed_paths.clear()

    target = root / "src" / "util.py"
    original_size = target.stat().st_size
    target.write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")
    assert target.stat().st_size == original_size
    rescan(client, repo_id)

    assert parsed_paths == ["src/util.py"]
    assert symbol_names(settings, repo_id, "src/util.py") == ["sub"]


def test_restored_mtime_content_edit_is_detected(
    indexed: dict[str, object], parsed_paths: list[str]
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    root: Path = indexed["root"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    stored_mtime = int(file_rows(settings, repo_id)["src/util.py"]["mtime_ns"])
    parsed_paths.clear()

    target = root / "src" / "util.py"
    target.write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")
    os.utime(target, ns=(stored_mtime, stored_mtime))
    assert target.stat().st_mtime_ns == stored_mtime
    rescan(client, repo_id)

    assert parsed_paths == ["src/util.py"]
    assert symbol_names(settings, repo_id, "src/util.py") == ["sub"]


def test_touched_but_identical_file_is_not_reparsed_and_metadata_is_refreshed(
    indexed: dict[str, object], parsed_paths: list[str]
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    root: Path = indexed["root"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    parsed_paths.clear()

    target = root / "src" / "util.py"
    os.utime(target, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
    rescan(client, repo_id)

    assert parsed_paths == []
    row = file_rows(settings, repo_id)["src/util.py"]
    assert int(row["mtime_ns"]) == 1_000_000_000_000_000_000


def test_unsupported_file_hash_is_refreshed_when_content_changes(
    indexed: dict[str, object], parsed_paths: list[str]
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    root: Path = indexed["root"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    parsed_paths.clear()

    (root / "README.md").write_bytes(b"# Changed notes\n")
    rescan(client, repo_id)

    assert parsed_paths == []
    assert file_rows(settings, repo_id)["README.md"]["content_hash"] == hash_source(
        b"# Changed notes\n"
    )


def test_rename_is_processed_as_delete_plus_new(
    indexed: dict[str, object], parsed_paths: list[str]
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    root: Path = indexed["root"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    parsed_paths.clear()

    (root / "src" / "util.py").rename(root / "src" / "helpers.py")
    rescan(client, repo_id)

    rows = file_rows(settings, repo_id)
    assert "src/util.py" not in rows
    assert "src/helpers.py" in rows
    assert symbol_names(settings, repo_id, "src/helpers.py") == ["add"]
    assert parsed_paths == ["src/helpers.py"]


def test_unreadable_existing_file_keeps_its_previous_record(
    indexed: dict[str, object], parsed_paths: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    before = file_rows(settings, repo_id)["src/util.py"]
    util_symbols = symbol_ids(settings, repo_id, "src/util.py")
    parsed_paths.clear()

    original_observe = service_module.observe_file

    def unreadable_util(rel_path: str, path: Path) -> ObservedFile:
        if rel_path == "src/util.py":
            return ObservedFile(rel_path=rel_path, content_hash=None)
        return original_observe(rel_path, path)

    monkeypatch.setattr(service_module, "observe_file", unreadable_util)
    rescan(client, repo_id)

    after = file_rows(settings, repo_id)["src/util.py"]
    assert after["id"] == before["id"]
    assert after["content_hash"] == before["content_hash"]
    assert symbol_ids(settings, repo_id, "src/util.py") == util_symbols
    assert parsed_paths == []


def test_files_under_an_unreadable_directory_keep_their_records(
    indexed: dict[str, object], parsed_paths: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    button_before = file_rows(settings, repo_id)["src/components/Button.tsx"]
    parsed_paths.clear()

    original_scandir = scanner_module._scandir

    def denied(path: Path):
        if Path(path).name == "components":
            raise PermissionError("denied")
        return original_scandir(path)

    monkeypatch.setattr(scanner_module, "_scandir", denied)
    rescan(client, repo_id)

    rows = file_rows(settings, repo_id)
    assert "src/components/Button.tsx" in rows
    assert rows["src/components/Button.tsx"]["id"] == button_before["id"]
    assert symbol_names(settings, repo_id, "src/components/Button.tsx") == ["Button"]
    assert parsed_paths == []


def test_entry_whose_link_status_cannot_be_read_keeps_its_record(
    indexed: dict[str, object], parsed_paths: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings: Settings = indexed["settings"]  # type: ignore[assignment]
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    util_id = file_rows(settings, repo_id)["src/util.py"]["id"]
    parsed_paths.clear()

    original_is_link = scanner_module._is_link

    def flaky_is_link(entry):
        if entry.name == "util.py":
            raise OSError("link status unavailable")
        return original_is_link(entry)

    monkeypatch.setattr(scanner_module, "_is_link", flaky_is_link)
    rescan(client, repo_id)

    assert file_rows(settings, repo_id)["src/util.py"]["id"] == util_id
    assert parsed_paths == []


def test_failed_incremental_update_leaves_no_inconsistent_rows(
    client: TestClient, sample_repo: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    (sample_repo / "src" / "base.ts").write_text("export const base = 1;\n", encoding="utf-8")
    (sample_repo / "src" / "consumer.ts").write_text(
        'import { base } from "./base";\nexport const value = base;\n', encoding="utf-8"
    )
    repo = import_and_scan(client, sample_repo)
    repo_id = int(repo["id"])

    (sample_repo / "src" / "base.ts").write_text("export const base = 3;\n", encoding="utf-8")

    def broken(*args, **kwargs):
        raise RuntimeError("simulated failure while resolving imports")

    original_insert_edges = publication_module._insert_edges
    monkeypatch.setattr(publication_module, "_insert_edges", broken)
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    assert response.status_code == 202
    run = wait_for_scan(client, repo_id)
    assert run["status"] == "failed"
    assert orphan_counts(settings) == {"symbols": 0, "edges": 0, "chunks": 0}

    monkeypatch.setattr(publication_module, "_insert_edges", original_insert_edges)
    rescan(client, repo_id)
    rows = file_rows(settings, repo_id)
    assert {"src/base.ts", "src/consumer.ts"} <= set(rows)
    assert [row["status"] for row in import_edges(settings, repo_id, "src/consumer.ts")] == [
        "resolved"
    ]
    assert orphan_counts(settings) == {"symbols": 0, "edges": 0, "chunks": 0}


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_interrupted_scan_leaves_changed_file_marked_for_reprocessing(
    client: TestClient,
    indexed: dict[str, object],
    settings: Settings,
    parsed_paths: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root: Path = indexed["root"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    parsed_paths.clear()
    before_row = file_rows(settings, repo_id)["src/util.py"]
    before_generation = query(
        settings, "SELECT index_generation FROM repos WHERE id = ?", (repo_id,)
    )[0]["index_generation"]

    (root / "src" / "util.py").write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")

    def crash(*args, **kwargs):
        raise SimulatedCrash()

    monkeypatch.setattr(service_module, "run_intelligence", crash)
    client.post(f"/api/v1/repos/{repo_id}/scan")
    wait_until_idle(repo_id)

    # A crash before publication must leave the published snapshot untouched.
    row = file_rows(settings, repo_id)["src/util.py"]
    assert row["content_hash"] == before_row["content_hash"]
    assert symbol_names(settings, repo_id, "src/util.py") == ["add"]
    assert (
        query(settings, "SELECT index_generation FROM repos WHERE id = ?", (repo_id,))[0][
            "index_generation"
        ]
        == before_generation
    )

    monkeypatch.setattr(service_module, "run_intelligence", run_intelligence_original)
    rescan(client, repo_id)
    assert "src/util.py" in parsed_paths
    assert symbol_names(settings, repo_id, "src/util.py") == ["sub"]
    assert file_rows(settings, repo_id)["src/util.py"]["content_hash"] is not None


def test_two_repositories_do_not_affect_each_other(
    client: TestClient, sample_repo: Path, tmp_path: Path, settings: Settings
) -> None:
    other = tmp_path / "other-repo"
    other.mkdir()
    (other / "util.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    first = import_and_scan(client, sample_repo)
    second = import_and_scan(client, other)
    first_id, second_id = int(first["id"]), int(second["id"])
    second_before = file_rows(settings, second_id)
    second_symbols = symbol_ids(settings, second_id, "util.py")

    (sample_repo / "src" / "util.py").unlink()
    (sample_repo / "src" / "app.ts").write_text("export const changed = 9;\n", encoding="utf-8")
    rescan(client, first_id)

    assert "src/util.py" not in file_rows(settings, first_id)
    second_after = file_rows(settings, second_id)
    assert {path: row["id"] for path, row in second_after.items()} == {
        path: row["id"] for path, row in second_before.items()
    }
    assert symbol_ids(settings, second_id, "util.py") == second_symbols


def test_repeated_scans_do_not_duplicate_records(
    indexed: dict[str, object], settings: Settings
) -> None:
    client: TestClient = indexed["client"]  # type: ignore[assignment]
    repo_id = int(indexed["repo"]["id"])  # type: ignore[index]
    expected_files = len(file_rows(settings, repo_id))
    expected_symbols = len(query(settings, "SELECT id FROM symbols WHERE repo_id = ?", (repo_id,)))

    for _ in range(3):
        rescan(client, repo_id)

    rows = query(
        settings,
        "SELECT rel_path, COUNT(*) AS copies FROM files WHERE repo_id = ? GROUP BY rel_path",
        (repo_id,),
    )
    assert all(int(row["copies"]) == 1 for row in rows)
    assert len(rows) == expected_files
    assert len(query(settings, "SELECT id FROM symbols WHERE repo_id = ?", (repo_id,))) == expected_symbols
