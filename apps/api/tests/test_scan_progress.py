"""Live scan progress API, stale-run protection and restart reconstruction."""

from __future__ import annotations

import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, build_settings
from app.db.connection import connect
from app.indexer import progress as progress_module
from app.indexer import service as service_module
from app.indexer.cancellation import ScanCancellation
from tests.helpers import import_and_scan
from tests.test_incremental_indexing import query, rescan
from tests.test_scan_cancellation import (
    Gate,
    pause_call,
    start_scan,
    wait_idle,
    wait_terminal,
)


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def build_repo(root: Path, files: int = 40) -> None:
    for index in range(files):
        write(root, f"pkg/f{index:02d}.py", f"def func_{index}(v):\n    return v + {index}\n")


def progress(client: TestClient, repo_id: int) -> dict:
    response = client.get(f"/api/v1/repos/{repo_id}/scan/progress")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture(autouse=True)
def clean_progress():
    progress_module.reset_for_tests()
    yield
    progress_module.reset_for_tests()


@pytest.fixture
def repo(client: TestClient, tmp_path: Path, settings: Settings):
    root = tmp_path / "progress-repo"
    build_repo(root)
    imported = import_and_scan(client, root)
    return client, int(imported["id"]), root, settings


def test_no_scan_returns_scan_not_found(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "never-scanned"
    write(root, "a.py", "def a():\n    return 1\n")
    repo = client.post("/api/v1/repos", json={"path": str(root)}).json()

    response = client.get(f"/api/v1/repos/{repo['id']}/scan/progress")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "scan_not_found"


def test_unknown_repository_returns_404(client: TestClient) -> None:
    response = client.get("/api/v1/repos/99999/scan/progress")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "repository_not_found"


def test_completed_progress_reports_final_counters(repo) -> None:
    client, repo_id, _root, _settings = repo

    payload = progress(client, repo_id)

    assert payload["status"] == "completed"
    assert payload["phase"] == "completed"
    assert payload["publication_started"] is True
    assert payload["cancellation_requested"] is False
    assert payload["files_parsed"] == 40
    assert payload["symbols_extracted"] == 40
    assert payload["imports_extracted"] == 0
    assert payload["dependencies_resolved"] == 0
    assert payload["error_code"] is None
    assert payload["error_message"] is None
    assert payload["elapsed_seconds"] is not None


def test_live_progress_while_hashing_and_cancelled_terminal(
    repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, _root, _settings = repo
    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)

    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    live = progress(client, repo_id)
    assert live["run_id"] == run_id
    assert live["status"] == "running"
    assert live["phase"] == "hashing"
    assert live["phase_label"].startswith("Checking file changes")
    assert live["files_discovered"] == 40
    assert live["files_hashed"] is None or 0 <= live["files_hashed"] <= 40

    accepted = client.post(
        f"/api/v1/repos/{repo_id}/scan/cancel", json={"run_id": run_id}
    )
    assert accepted.status_code == 202
    cancelling = progress(client, repo_id)
    assert cancelling["cancellation_requested"] is True

    gate.release.set()
    wait_idle(repo_id)
    wait_terminal(client, repo_id)

    terminal = progress(client, repo_id)
    assert terminal["status"] == "cancelled"
    assert terminal["phase"] == "cancelled"
    assert terminal["cancellation_requested"] is True
    assert terminal["publication_started"] is False


def test_failed_progress_uses_safe_error(monkeypatch: pytest.MonkeyPatch, client: TestClient, tmp_path: Path, settings: Settings) -> None:
    root = tmp_path / "failing-progress"
    build_repo(root, files=4)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])

    secret = r"C:\private\secret\path\file.py"
    monkeypatch.setattr(
        service_module,
        "run_intelligence",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError(secret)),
    )
    write(root, "pkg/f00.py", "def func_0(v):\n    return v - 1\n")
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    wait_terminal(client, repo_id)
    wait_idle(repo_id)

    payload = progress(client, repo_id)
    assert payload["status"] == "failed"
    assert payload["phase"] == "failed"
    assert payload["error_code"] == "scan_failed"
    assert "previous index is still available" in payload["error_message"]
    assert secret not in payload["error_message"]


def test_progress_counters_are_monotonic_and_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    progress_module.start(repo_id=1, run_id=7)
    state = progress_module._states[1]
    assert state.run_id == 7

    progress_module.update(1, 7, phase="hashing", files_hashed=10)
    progress_module.update(1, 7, files_hashed=4, files_discovered=20)
    payload = progress_module.live_payload(1)
    assert payload["files_hashed"] == 10
    assert payload["files_discovered"] == 20

    progress_module.finish(1, 7, "completed")
    first_terminal = progress_module.live_payload(1)
    time.sleep(0.02)
    progress_module.update(1, 7, phase="hashing", files_hashed=99)
    terminal = progress_module.live_payload(1)
    assert terminal["phase"] == "completed"
    assert terminal["files_hashed"] == 10
    assert terminal["elapsed_seconds"] == first_terminal["elapsed_seconds"]

    # A newer run replaces the state; updates for the old run are ignored.
    progress_module.start(repo_id=1, run_id=8)
    progress_module.update(1, 7, files_hashed=123)
    newer = progress_module.live_payload(1)
    assert newer["run_id"] == 8
    assert newer["files_hashed"] is None


def test_test_only_delay_header_is_cancellable(repo) -> None:
    client, repo_id, root, _settings = repo
    write(root, "pkg/f00.py", "def func_0(v):\n    return v - 99\n")

    response = client.post(
        f"/api/v1/repos/{repo_id}/scan",
        headers={"x-repoatlas-test-scan-delay-ms": "5000"},
    )
    assert response.status_code == 202, response.text
    run_id = int(response.json()["run_id"])

    deadline = time.monotonic() + 10
    while progress(client, repo_id)["run_id"] != run_id:
        if time.monotonic() > deadline:
            raise AssertionError("scan progress did not start")
        time.sleep(0.01)

    started = time.monotonic()
    accepted = client.post(
        f"/api/v1/repos/{repo_id}/scan/cancel", json={"run_id": run_id}
    )
    assert accepted.status_code == 202, accepted.text
    wait_idle(repo_id)
    run = wait_terminal(client, repo_id)

    assert time.monotonic() - started < 3
    assert run["status"] == "cancelled"
    assert progress(client, repo_id)["status"] == "cancelled"


def test_test_only_delay_is_ignored_outside_test_environment(tmp_path: Path) -> None:
    development = build_settings(
        environment="development",
        log_level="WARNING",
        log_json=False,
        data_dir=tmp_path / "data",
    )
    started = time.monotonic()
    service_module._apply_test_delay(development, 5000, ScanCancellation(1))
    assert time.monotonic() - started < 0.5


def test_restart_reconstructs_terminal_progress_from_run_row(repo) -> None:
    client, repo_id, _root, _settings = repo
    progress_module.reset_for_tests()

    payload = progress(client, repo_id)

    assert payload["status"] == "completed"
    assert payload["files_parsed"] == 40
    assert payload["symbols_extracted"] == 40


def test_restart_during_discovery_marks_run_failed(settings: Settings, tmp_path: Path) -> None:
    with closing(connect(settings.database_path)) as connection:
        from app.db.connection import apply_migrations

        apply_migrations(connection, settings.migrations_dir)
        repo_id = int(
            connection.execute(
                "INSERT INTO repos (name, root_path, status, index_generation, file_count, last_indexed_at) "
                "VALUES ('existing', 'C:/existing', 'indexing', 3, 10, '2026-01-01T00:00:00.000Z')"
            ).lastrowid
        )
        run_id = int(
            connection.execute(
                "INSERT INTO index_runs (repo_id, status, trigger) VALUES (?, 'running', 'manual')",
                (repo_id,),
            ).lastrowid
        )
        connection.commit()

        recovered = service_module.reconcile_interrupted_scans(connection)
        run = connection.execute(
            "SELECT status FROM index_runs WHERE id = ?", (run_id,)
        ).fetchone()
        repo = connection.execute(
            "SELECT status FROM repos WHERE id = ?", (repo_id,)
        ).fetchone()

    assert recovered == 1
    assert run["status"] == "failed"
    assert repo["status"] == "ready"
    progress_module.reset_for_tests()


def test_restart_on_initial_scan_leaves_error(settings: Settings) -> None:
    with closing(connect(settings.database_path)) as connection:
        from app.db.connection import apply_migrations

        apply_migrations(connection, settings.migrations_dir)
        repo_id = int(
            connection.execute(
                "INSERT INTO repos (name, root_path, status) VALUES ('fresh', 'C:/fresh', 'indexing')"
            ).lastrowid
        )
        connection.execute(
            "INSERT INTO index_runs (repo_id, status, trigger) VALUES (?, 'running', 'manual')",
            (repo_id,),
        )
        connection.commit()
        service_module.reconcile_interrupted_scans(connection)
        status = connection.execute(
            "SELECT status FROM repos WHERE id = ?", (repo_id,)
        ).fetchone()["status"]

    assert status == "error"


def test_restart_sweeps_orphan_staging_and_does_not_touch_completed_runs(
    settings: Settings,
) -> None:
    from app.indexer.staging import staging_path, sweep_staging

    with closing(connect(settings.database_path)) as connection:
        from app.db.connection import apply_migrations

        apply_migrations(connection, settings.migrations_dir)
        repo_id = int(
            connection.execute(
                "INSERT INTO repos (name, root_path, status, index_generation) "
                "VALUES ('done', 'C:/done', 'ready', 2)"
            ).lastrowid
        )
        run_id = int(
            connection.execute(
                "INSERT INTO index_runs (repo_id, status, trigger) VALUES (?, 'completed', 'manual')",
                (repo_id,),
            ).lastrowid
        )
        connection.commit()

        settings.staging_dir.mkdir(parents=True, exist_ok=True)
        leftover = staging_path(settings, repo_id, run_id + 1)
        leftover.write_bytes(b"orphan")
        sweep_staging(settings)

        status = connection.execute(
            "SELECT status FROM index_runs WHERE id = ?", (run_id,)
        ).fetchone()["status"]

    assert not leftover.exists()
    assert status == "completed"
