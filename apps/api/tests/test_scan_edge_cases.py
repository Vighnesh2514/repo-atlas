"""Stage 5.1: rename, unreadable paths, truncated rename and post-publish crashes."""

from __future__ import annotations

import json
import logging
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


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def generation(settings: Settings, repo_id: int) -> int:
    return int(
        query(settings, "SELECT index_generation FROM repos WHERE id = ?", (repo_id,))[0][
            "index_generation"
        ]
    )


def repo_status(settings: Settings, repo_id: int) -> str:
    return str(query(settings, "SELECT status FROM repos WHERE id = ?", (repo_id,))[0]["status"])


def run_status(settings: Settings, run_id: int) -> str:
    return str(query(settings, "SELECT status FROM index_runs WHERE id = ?", (run_id,))[0]["status"])


def edge_ids(settings: Settings, repo_id: int, rel_path: str) -> list[int]:
    return [
        int(row["id"])
        for row in query(
            settings,
            """
            SELECT e.id FROM edges e JOIN files f ON f.id = e.src_file_id
            WHERE f.repo_id = ? AND f.rel_path = ? ORDER BY e.id
            """,
            (repo_id, rel_path),
        )
    ]


def chunk_count(settings: Settings, file_id: int) -> int:
    return int(
        query(settings, "SELECT COUNT(*) FROM code_chunks WHERE file_id = ?", (file_id,))[0][0]
    )


def fts_count(settings: Settings, term: str) -> int:
    return int(
        query(settings, "SELECT COUNT(*) FROM code_chunks_fts WHERE code_chunks_fts MATCH ?", (term,))[0][0]
    )


# ------------------------------------------------------------------ part 1: rename


def test_rename_is_delete_plus_new_and_importers_reresolve(
    client: TestClient, tmp_path: Path, settings: Settings, parsed_paths: list[str]
) -> None:
    root = tmp_path / "rename-repo"
    write(root, "src/target.ts", "export const target = 1;\n")
    write(root, "src/a.ts", 'import { target } from "./target";\nexport const a = target;\n')
    write(root, "src/b.ts", 'import { target } from "./target";\nexport const b = target;\n')
    repo_id = int(import_and_scan(client, root)["id"])
    parsed_paths.clear()

    (root / "src" / "target.ts").rename(root / "src" / "renamed.ts")
    write(root, "src/a.ts", 'import { target } from "./renamed";\nexport const a = target;\n')
    run = rescan(client, repo_id)
    run_id = int(run["id"])

    rows = file_rows(settings, repo_id)
    assert "src/target.ts" not in rows
    assert "src/renamed.ts" in rows
    new_id = int(rows["src/renamed.ts"]["id"])
    # A rename is delete+insert, but SQLite may hand the freed maximum rowid to
    # the new row. The row is genuinely rebuilt (new run, fresh derived rows);
    # a strictly new id would require AUTOINCREMENT (see stage report).
    assert int(rows["src/renamed.ts"]["index_run_id"]) == run_id
    assert int(rows["src/renamed.ts"]["content_hash"] is not None) == 1
    assert chunk_count(settings, new_id) > 0
    assert symbol_names(settings, repo_id, "src/renamed.ts") == ["target"]
    assert fts_count(settings, "target") >= 1

    a_edges = import_edges(settings, repo_id, "src/a.ts")
    assert [row["status"] for row in a_edges] == ["resolved"]
    assert int(a_edges[0]["dst_file_id"]) == new_id

    b_edges = import_edges(settings, repo_id, "src/b.ts")
    # Re-resolution replaced the edge rather than adding a second one.
    assert len(b_edges) == 1
    assert [row["status"] for row in b_edges] == ["unresolved"]
    assert b_edges[0]["dst_file_id"] is None

    with closing(connect(settings.database_path)) as connection:
        assert_integrity(connection)


# --------------------------------------------------------------- part 2: unreadable


def test_unreadable_file_keeps_record_and_is_processed_when_readable_again(
    client: TestClient, sample_repo: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch, parsed_paths: list[str]
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])
    before = file_rows(settings, repo_id)["src/util.py"]
    before_symbols = symbol_names(settings, repo_id, "src/util.py")
    parsed_paths.clear()

    original_observe = service_module.observe_file

    def unreadable(rel_path: str, path: Path):
        if rel_path == "src/util.py":
            from app.indexer.change_detection import ObservedFile

            return ObservedFile(rel_path=rel_path, content_hash=None)
        return original_observe(rel_path, path)

    monkeypatch.setattr(service_module, "observe_file", unreadable)
    rescan(client, repo_id)

    after = file_rows(settings, repo_id)["src/util.py"]
    assert int(after["id"]) == int(before["id"])
    assert after["content_hash"] == before["content_hash"]
    assert symbol_names(settings, repo_id, "src/util.py") == before_symbols
    assert parsed_paths == []

    # Readable again, with changed content: the next scan must process it.
    monkeypatch.setattr(service_module, "observe_file", original_observe)
    (sample_repo / "src" / "util.py").write_text("def sub(a, b):\n    return a - b\n", encoding="utf-8")
    rescan(client, repo_id)

    assert parsed_paths == ["src/util.py"]
    assert symbol_names(settings, repo_id, "src/util.py") == ["sub"]
    assert int(file_rows(settings, repo_id)["src/util.py"]["id"]) == int(before["id"])


# ------------------------------------------------------------- part 3: unreadable dir


def test_unreadable_directory_keeps_descendants_edges_and_symbols(
    client: TestClient, tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch, parsed_paths: list[str]
) -> None:
    root = tmp_path / "dir-repo"
    write(root, "src/lib/target.ts", "export const target = 1;\n")
    write(root, "src/a.ts", 'import { target } from "./lib/target";\nexport const a = target;\n')
    repo_id = int(import_and_scan(client, root)["id"])
    before = file_rows(settings, repo_id)["src/lib/target.ts"]
    before_symbols = symbol_names(settings, repo_id, "src/lib/target.ts")
    before_edges = edge_ids(settings, repo_id, "src/a.ts")
    before_edge = import_edges(settings, repo_id, "src/a.ts")[0]
    parsed_paths.clear()

    original_scandir = scanner_module._scandir

    def denied(path: Path):
        if Path(path).name == "lib":
            raise PermissionError("denied")
        return original_scandir(path)

    monkeypatch.setattr(scanner_module, "_scandir", denied)
    rescan(client, repo_id)

    rows = file_rows(settings, repo_id)
    assert "src/lib/target.ts" in rows
    assert int(rows["src/lib/target.ts"]["id"]) == int(before["id"])
    assert symbol_names(settings, repo_id, "src/lib/target.ts") == before_symbols
    assert edge_ids(settings, repo_id, "src/a.ts") == before_edges
    after_edge = import_edges(settings, repo_id, "src/a.ts")[0]
    assert int(after_edge["dst_file_id"]) == int(before_edge["dst_file_id"])
    assert {"src", "src/lib"} <= {
        row["rel_path"]
        for row in query(settings, "SELECT rel_path FROM directories WHERE repo_id = ?", (repo_id,))
    }
    assert parsed_paths == []

    # Readable again: nothing was lost and nothing is reparsed.
    monkeypatch.setattr(scanner_module, "_scandir", original_scandir)
    rescan(client, repo_id)
    assert file_rows(settings, repo_id)["src/lib/target.ts"]["content_hash"] == before["content_hash"]
    assert edge_ids(settings, repo_id, "src/a.ts") == before_edges


# --------------------------------------------------------- part 4: truncated rename


def test_truncated_rename_keeps_old_path_then_converges(
    client: TestClient, tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "truncated-repo"
    write(root, "aaa_old.ts", "export const moved = 1;\n")
    write(root, "zzz_other.ts", "export const other = 1;\n")
    repo_id = int(import_and_scan(client, root)["id"])
    old_row = file_rows(settings, repo_id)["aaa_old.ts"]
    assert int(query(settings, "SELECT file_count FROM repos WHERE id = ?", (repo_id,))[0][0]) == 2

    (root / "aaa_old.ts").rename(root / "aaa_new.ts")

    def limited(**kwargs):
        return RealScanLimits(**{**kwargs, "max_files": 1})

    monkeypatch.setattr(service_module, "ScanLimits", limited)
    run = rescan(client, repo_id)

    assert bool(run["truncated"]) is True
    after_truncated = file_rows(settings, repo_id)
    # The old row was not deleted and the new path was added: duplicate content,
    # which the next complete scan resolves.
    assert {"aaa_old.ts", "aaa_new.ts", "zzz_other.ts"} == set(after_truncated)
    assert int(after_truncated["aaa_old.ts"]["id"]) == int(old_row["id"])
    assert after_truncated["aaa_old.ts"]["content_hash"] == after_truncated["aaa_new.ts"]["content_hash"]
    new_id = int(after_truncated["aaa_new.ts"]["id"])

    monkeypatch.setattr(service_module, "ScanLimits", RealScanLimits)
    run = rescan(client, repo_id)

    assert bool(run["truncated"]) is False
    converged = file_rows(settings, repo_id)
    assert set(converged) == {"aaa_new.ts", "zzz_other.ts"}
    assert int(converged["aaa_new.ts"]["id"]) == new_id
    assert int(query(settings, "SELECT file_count FROM repos WHERE id = ?", (repo_id,))[0][0]) == 2
    with closing(connect(settings.database_path)) as connection:
        assert_integrity(connection)


# --------------------------------------------------- part 5: post-publication crash


def crash_after_publication(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("crash after publication")

    monkeypatch.setattr(service_module, "_store_config_hashes", boom)


def scan_completed_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.getMessage() == "scan_completed"]


def wait_for_scan_completed(
    caplog: pytest.LogCaptureFixture, timeout: float = 5.0
) -> list[logging.LogRecord]:
    """The run row can become terminal just before the follow-up log is emitted."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        records = scan_completed_records(caplog)
        if records:
            return records
        time.sleep(0.02)
    raise AssertionError("scan_completed was not logged")


def test_crash_after_publication_keeps_snapshot_and_recovers_config(
    client: TestClient,
    tmp_path: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="app.indexer.service")
    root = tmp_path / "crash-repo"
    write(
        root,
        "src/tsconfig.json",
        json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["old/*"]}}}),
    )
    write(root, "src/a.ts", 'import { util } from "@lib/util";\nexport const a = util;\n')
    write(root, "src/old/util.ts", "export const util = 1;\n")
    write(root, "src/new/util.ts", "export const util = 2;\n")
    repo_id = int(import_and_scan(client, root)["id"])
    baseline = generation(settings, repo_id)
    assert int(import_edges(settings, repo_id, "src/a.ts")[0]["dst_file_id"]) == int(
        file_rows(settings, repo_id)["src/old/util.ts"]["id"]
    )

    write(
        root,
        "src/tsconfig.json",
        json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["new/*"]}}}),
    )
    touched = root / "src" / "a.ts"
    os.utime(touched, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))

    crash_after_publication(monkeypatch)
    caplog.clear()
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    run_id = response.json()["run_id"]
    wait_until_idle(repo_id)

    # Publication committed before the crash: data and status are the new ones.
    assert run_status(settings, run_id) == "completed"
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == baseline + 1
    edges = import_edges(settings, repo_id, "src/a.ts")
    assert int(edges[0]["dst_file_id"]) == int(file_rows(settings, repo_id)["src/new/util.ts"]["id"])
    with closing(connect(settings.database_path)) as connection:
        assert_integrity(connection)
    # The config-hash write failed, but the independent mtime refresh still ran.
    assert (
        int(file_rows(settings, repo_id)["src/a.ts"]["mtime_ns"])
        == 1_000_000_000_000_000_000
    )

    # Recovery scan: stale config metadata is detected and re-resolution happens.
    monkeypatch.setattr(
        service_module, "_store_config_hashes", _original_store_config_hashes
    )
    caplog.clear()
    rescan(client, repo_id)
    completed = wait_for_scan_completed(caplog)
    assert completed and completed[-1].config_changed is True
    assert completed[-1].reresolve_importers is True
    assert int(file_rows(settings, repo_id)["src/a.ts"]["mtime_ns"]) == 1_000_000_000_000_000_000
    assert generation(settings, repo_id) == baseline + 2

    # Once stored, the next scan is incremental again.
    caplog.clear()
    rescan(client, repo_id)
    completed = wait_for_scan_completed(caplog)
    assert completed[-1].config_changed is False
    assert completed[-1].reresolve_importers is False


_original_store_config_hashes = service_module._store_config_hashes
