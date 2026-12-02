"""Post-publication failures must never be reported as a failed scan."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import connect
from app.indexer import service as service_module
from tests.helpers import import_and_scan
from tests.test_incremental_indexing import file_rows, import_edges, query, symbol_names
from tests.test_publication import assert_integrity
from tests.test_scan_cancellation import (
    Gate,
    build_repo,
    generation,
    pause_call,
    run_row,
    start_scan,
    wait_idle,
    wait_terminal,
)


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def repo_status(settings: Settings, repo_id: int) -> str:
    return str(query(settings, "SELECT status FROM repos WHERE id = ?", (repo_id,))[0]["status"])


def staging_leftovers(settings: Settings) -> list[Path]:
    if not settings.staging_dir.is_dir():
        return []
    return sorted(settings.staging_dir.glob("*.staging.db*"))


def event_names(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        str(getattr(record, "event", ""))
        for record in caplog.records
        if getattr(record, "event", None)
    ]


def post_publication_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "scan_post_publication_failed"
    ]


def scan(client: TestClient, repo_id: int) -> int:
    return start_scan(client, repo_id)


@pytest.fixture
def indexed(client: TestClient, tmp_path: Path, settings: Settings):
    root = build_repo(tmp_path, "post-publish-repo")
    repo = import_and_scan(client, root)
    return client, int(repo["id"]), root, settings


def test_store_config_hashes_failure_keeps_completed_state(
    indexed, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client, repo_id, root, settings = indexed
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 30\n")

    def boom(*args, **kwargs):
        raise RuntimeError("config hash store failed")

    monkeypatch.setattr(service_module, "_store_config_hashes", boom)
    caplog.set_level(logging.INFO, logger="app.indexer.service")
    caplog.clear()

    run_id = scan(client, repo_id)
    run = wait_terminal(client, repo_id)
    wait_idle(repo_id)

    assert run["status"] == "completed"
    assert run_row(settings, run_id)["status"] == "completed"
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == before_generation + 1
    assert symbol_names(settings, repo_id, "core.py") == ["calculate"]
    assert staging_leftovers(settings) == []

    events = event_names(caplog)
    assert "scan_failed" not in events
    assert "scan_completed" in events
    failures = post_publication_records(caplog)
    assert failures
    assert failures[0].operation == "store_config_hashes"
    assert failures[0].run_id == run_id
    assert failures[0].repo_id == repo_id
    assert failures[0].error_type == "RuntimeError"

    with closing(connect(settings.database_path)) as connection:
        assert_integrity(connection)


def test_metadata_refresh_failure_keeps_completed_state(
    indexed, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client, repo_id, root, settings = indexed
    before_generation = generation(settings, repo_id)
    target = root / "core.py"
    os.utime(target, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))

    def boom(*args, **kwargs):
        raise RuntimeError("metadata refresh failed")

    monkeypatch.setattr(service_module, "_refresh_unchanged_metadata", boom)
    caplog.set_level(logging.INFO, logger="app.indexer.service")
    caplog.clear()

    run = scan(client, repo_id)
    result = wait_terminal(client, repo_id)
    wait_idle(repo_id)

    assert result["status"] == "completed"
    assert run_row(settings, run)["status"] == "completed"
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == before_generation + 1
    assert "scan_failed" not in event_names(caplog)
    failures = post_publication_records(caplog)
    assert failures and failures[0].operation == "refresh_unchanged_metadata"

    # The earlier config-hash write still ran.
    stored = query(
        settings,
        "SELECT value_json FROM settings WHERE key = ?",
        (f"resolver_config:{repo_id}",),
    )
    assert stored and stored[0]["value_json"]


def test_unexpected_post_publication_exception_is_not_a_scan_failure(
    indexed, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client, repo_id, root, settings = indexed
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 31\n")

    original_info = service_module.logger.info

    def failing_info(message, *args, **kwargs):
        if message == "scan_completed":
            raise RuntimeError("log sink failure")
        return original_info(message, *args, **kwargs)

    monkeypatch.setattr(service_module.logger, "info", failing_info)
    caplog.set_level(logging.INFO, logger="app.indexer.service")
    caplog.clear()

    run_id = scan(client, repo_id)
    run = wait_terminal(client, repo_id)
    wait_idle(repo_id)

    assert run["status"] == "completed"
    assert run_row(settings, run_id)["status"] == "completed"
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == before_generation + 1
    events = event_names(caplog)
    assert "scan_failed" not in events
    failures = post_publication_records(caplog)
    assert failures and failures[0].operation == "post_publication"


def test_failure_before_publication_still_marks_the_run_failed(
    indexed, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client, repo_id, root, settings = indexed
    before = file_rows(settings, repo_id)
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 32\n")

    def boom(*args, **kwargs):
        raise RuntimeError("staging failure")

    monkeypatch.setattr(service_module, "run_intelligence", boom)
    caplog.set_level(logging.INFO, logger="app.indexer.service")
    caplog.clear()

    run_id = scan(client, repo_id)
    run = wait_terminal(client, repo_id)
    wait_idle(repo_id)

    assert run["status"] == "failed"
    assert run_row(settings, run_id)["status"] == "failed"
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == before_generation
    assert file_rows(settings, repo_id) == before
    events = event_names(caplog)
    assert "scan_failed" in events
    assert not post_publication_records(caplog)


def test_cancellation_before_publication_still_produces_cancelled(
    indexed, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client, repo_id, root, settings = indexed
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 33\n")

    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    caplog.set_level(logging.INFO, logger="app.indexer.service")
    caplog.clear()

    run_id = scan(client, repo_id)
    assert gate.entered.wait(15)
    response = client.post(
        f"/api/v1/repos/{repo_id}/scan/cancel", json={"run_id": run_id}
    )
    assert response.status_code == 202
    gate.release.set()
    wait_idle(repo_id)

    run = wait_terminal(client, repo_id)
    assert run["status"] == "cancelled"
    assert run_row(settings, run_id)["status"] == "cancelled"
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == before_generation
    events = event_names(caplog)
    assert "scan_failed" not in events
    assert "scan_cancelled" in events


def test_next_scan_repairs_stale_config_metadata(
    client: TestClient,
    tmp_path: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = tmp_path / "config-repair-repo"
    write(
        root,
        "src/tsconfig.json",
        json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["old/*"]}}}),
    )
    write(root, "src/a.ts", 'import { util } from "@lib/util";\nexport const a = util;\n')
    write(root, "src/old/util.ts", "export const util = 1;\n")
    write(root, "src/new/util.ts", "export const util = 2;\n")
    repo_id = int(import_and_scan(client, root)["id"])
    key = f"resolver_config:{repo_id}"
    old_stored = json.loads(
        query(settings, "SELECT value_json FROM settings WHERE key = ?", (key,))[0][
            "value_json"
        ]
    )

    new_tsconfig = json.dumps(
        {"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["new/*"]}}}
    )
    write(root, "src/tsconfig.json", new_tsconfig)

    def boom(*args, **kwargs):
        raise RuntimeError("config hash store failed")

    monkeypatch.setattr(service_module, "_store_config_hashes", boom)
    caplog.set_level(logging.INFO, logger="app.indexer.service")
    caplog.clear()
    run_id = scan(client, repo_id)
    assert wait_terminal(client, repo_id)["status"] == "completed"
    wait_idle(repo_id)
    assert run_row(settings, run_id)["status"] == "completed"
    assert "scan_failed" not in event_names(caplog)

    # Publication still applied the re-resolved edge.
    ids = file_rows(settings, repo_id)
    edges = import_edges(settings, repo_id, "src/a.ts")
    assert int(edges[0]["dst_file_id"]) == int(ids["src/new/util.ts"]["id"])

    # The stored hashes are stale because the post-publication write failed.
    stale = json.loads(
        query(settings, "SELECT value_json FROM settings WHERE key = ?", (key,))[0][
            "value_json"
        ]
    )
    current_hash = hashlib.sha256(new_tsconfig.encode("utf-8")).hexdigest()
    assert stale == old_stored
    assert stale["src/tsconfig.json"] != current_hash

    # The next scan detects the stale metadata, re-resolves, and repairs it.
    monkeypatch.setattr(
        service_module,
        "_store_config_hashes",
        _original_store_config_hashes,
    )
    caplog.clear()
    start_scan(client, repo_id)
    assert wait_terminal(client, repo_id)["status"] == "completed"
    wait_idle(repo_id)
    completed = [
        record for record in caplog.records if getattr(record, "event", None) == "scan_completed"
    ]
    assert completed[-1].config_changed is True
    assert completed[-1].reresolve_importers is True
    repaired = json.loads(
        query(settings, "SELECT value_json FROM settings WHERE key = ?", (key,))[0][
            "value_json"
        ]
    )
    assert repaired["src/tsconfig.json"] == current_hash

    caplog.clear()
    start_scan(client, repo_id)
    assert wait_terminal(client, repo_id)["status"] == "completed"
    wait_idle(repo_id)
    completed = [
        record for record in caplog.records if getattr(record, "event", None) == "scan_completed"
    ]
    assert completed[-1].config_changed is False


_original_store_config_hashes = service_module._store_config_hashes
