"""Cooperative scan cancellation: checkpoints, publication safety, cleanup."""

from __future__ import annotations

import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import connect
from app.indexer import intelligence as intelligence_module
from app.indexer import service as service_module
from app.indexer.cancellation import CancellationOutcome, ScanCancellation
from tests.helpers import import_and_scan
from tests.test_incremental_indexing import file_rows, query, symbol_names
from tests.test_publication import assert_integrity

TERMINAL = {"completed", "failed", "cancelled"}


class Gate:
    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def build_repo(tmp_path: Path, name: str = "cancel-repo") -> Path:
    root = tmp_path / name
    write(root, "core.py", "def calculate(value):\n    return value + 1\n")
    write(root, "a.py", "from core import calculate\n\ndef use():\n    return calculate(1)\n")
    return root


def pause_call(
    monkeypatch: pytest.MonkeyPatch,
    module,
    name: str,
    gate: Gate,
    *,
    call_number: int = 1,
    predicate=None,
) -> dict[str, int]:
    original = getattr(module, name)
    state = {"calls": 0}

    def wrapper(*args, **kwargs):
        state["calls"] += 1
        if state["calls"] == call_number and (predicate is None or predicate(*args, **kwargs)):
            gate.entered.set()
            if not gate.release.wait(15):
                raise AssertionError("test gate was never released")
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, wrapper)
    return state


def start_scan(client: TestClient, repo_id: int) -> int:
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    assert response.status_code == 202, response.text
    return int(response.json()["run_id"])


def wait_idle(repo_id: int, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while service_module.is_scanning(repo_id):
        if time.monotonic() > deadline:
            raise AssertionError("scan worker did not stop")
        time.sleep(0.01)


def wait_terminal(client: TestClient, repo_id: int, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
        if run is not None and run["status"] in TERMINAL:
            return run
        time.sleep(0.02)
    raise AssertionError("scan did not reach a terminal state")


def run_row(settings: Settings, run_id: int):
    return query(settings, "SELECT * FROM index_runs WHERE id = ?", (run_id,))[0]


def repo_status(settings: Settings, repo_id: int) -> str:
    return str(query(settings, "SELECT status FROM repos WHERE id = ?", (repo_id,))[0]["status"])


def generation(settings: Settings, repo_id: int) -> int:
    return int(
        query(settings, "SELECT index_generation FROM repos WHERE id = ?", (repo_id,))[0][
            "index_generation"
        ]
    )


def staging_leftovers(settings: Settings) -> list[Path]:
    if not settings.staging_dir.is_dir():
        return []
    return sorted(settings.staging_dir.glob("*.staging.db*"))


@pytest.fixture
def indexed(client: TestClient, tmp_path: Path, settings: Settings):
    root = build_repo(tmp_path)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    return client, repo_id, root, settings


# ---------------------------------------------------------------- checkpoints


def test_cancel_during_discovery_preserves_snapshot(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    before = file_rows(settings, repo_id)
    before_symbols = symbol_names(settings, repo_id, "core.py")
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 2\n")

    gate = Gate()
    observed = pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    outcome = service_module.request_cancellation(repo_id, run_id)
    gate.release.set()
    wait_idle(repo_id)
    run = wait_terminal(client, repo_id)

    # Discovery stopped before hashing the second file.
    assert observed["calls"] == 1
    assert outcome is CancellationOutcome.ACCEPTED
    assert run["status"] == "cancelled"
    assert run_row(settings, run_id)["status"] == "cancelled"
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == before_generation
    assert file_rows(settings, repo_id) == before
    assert symbol_names(settings, repo_id, "core.py") == before_symbols
    assert staging_leftovers(settings) == []
    with closing(connect(settings.database_path)) as connection:
        assert_integrity(connection)


def test_cancel_during_hashing_between_files(indexed, monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo_id, root, settings = indexed
    before = file_rows(settings, repo_id)
    before_generation = generation(settings, repo_id)
    write(root, "a.py", "from core import calculate\n\ndef use():\n    return calculate(2)\n")
    write(root, "core.py", "def calculate(value):\n    return value + 3\n")
    write(root, "z.py", "def last():\n    return 0\n")

    gate = Gate()
    # Pause after two files have been hashed, then cancel before the third.
    observed = pause_call(monkeypatch, service_module, "observe_file", gate, call_number=2)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    assert service_module.request_cancellation(repo_id, run_id) is CancellationOutcome.ACCEPTED
    gate.release.set()
    wait_idle(repo_id)

    assert observed["calls"] == 2
    assert wait_terminal(client, repo_id)["status"] == "cancelled"
    assert generation(settings, repo_id) == before_generation
    assert file_rows(settings, repo_id) == before
    assert staging_leftovers(settings) == []


def test_cancel_during_parsing(indexed, monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo_id, root, settings = indexed
    before = file_rows(settings, repo_id)
    before_generation = generation(settings, repo_id)
    write(root, "a.py", "from core import calculate\n\ndef use():\n    return calculate(9)\n")
    write(root, "core.py", "def calculate(value):\n    return value + 9\n")

    gate = Gate()
    parsed = pause_call(monkeypatch, intelligence_module, "_parse_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    assert service_module.request_cancellation(repo_id, run_id) is CancellationOutcome.ACCEPTED
    gate.release.set()
    wait_idle(repo_id)

    # The second parseable file was never parsed.
    assert parsed["calls"] == 1
    assert wait_terminal(client, repo_id)["status"] == "cancelled"
    assert generation(settings, repo_id) == before_generation
    assert file_rows(settings, repo_id) == before
    assert staging_leftovers(settings) == []


def test_cancel_at_the_publication_gate_never_publishes(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    before = file_rows(settings, repo_id)
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 4\n")

    gate = Gate()
    original_begin = ScanCancellation.begin_publication

    def paused_begin(self):
        gate.entered.set()
        if not gate.release.wait(15):
            raise AssertionError("publication gate was never released")
        return original_begin(self)

    monkeypatch.setattr(ScanCancellation, "begin_publication", paused_begin)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    # Cancellation wins the lock race with the final checkpoint.
    assert service_module.request_cancellation(repo_id, run_id) is CancellationOutcome.ACCEPTED
    gate.release.set()
    wait_idle(repo_id)

    assert run_row(settings, run_id)["status"] == "cancelled"
    assert generation(settings, repo_id) == before_generation
    assert file_rows(settings, repo_id) == before
    assert staging_leftovers(settings) == []


# --------------------------------------------------------------- publication


def test_cancel_during_publication_is_too_late_and_publication_completes(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 5\n")

    gate = Gate()
    original_publish = service_module.publish

    def paused_publish(*args, **kwargs):
        # begin_publication() has already succeeded at this point.
        gate.entered.set()
        if not gate.release.wait(15):
            raise AssertionError("publication was never released")
        return original_publish(*args, **kwargs)

    monkeypatch.setattr(service_module, "publish", paused_publish)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    outcome = service_module.request_cancellation(repo_id, run_id)
    gate.release.set()
    wait_idle(repo_id)
    run = wait_terminal(client, repo_id)

    assert outcome is CancellationOutcome.TOO_LATE
    assert run["status"] == "completed"
    assert run_row(settings, run_id)["status"] == "completed"
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == before_generation + 1
    assert symbol_names(settings, repo_id, "core.py") == ["calculate"]
    with closing(connect(settings.database_path)) as connection:
        assert_integrity(connection)


def test_cancel_after_publication_does_not_change_the_result(indexed) -> None:
    client, repo_id, root, settings = indexed
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 6\n")

    start_scan(client, repo_id)
    run = wait_terminal(client, repo_id)
    wait_idle(repo_id)
    assert run["status"] == "completed"

    outcome = service_module.request_cancellation(repo_id, int(run["id"]))

    assert outcome is CancellationOutcome.NO_ACTIVE_SCAN
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == before_generation + 1
    assert run_row(settings, run["id"])["status"] == "completed"


# ----------------------------------------------------------- requests / cleanup


def test_repeated_cancellation_requests_are_safe(indexed, monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo_id, root, settings = indexed
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 7\n")

    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    first = service_module.request_cancellation(repo_id, run_id)
    second = service_module.request_cancellation(repo_id, run_id)
    gate.release.set()
    wait_idle(repo_id)

    assert first is CancellationOutcome.ACCEPTED
    assert second is CancellationOutcome.ACCEPTED
    assert run_row(settings, run_id)["status"] == "cancelled"
    assert generation(settings, repo_id) == before_generation
    assert staging_leftovers(settings) == []


def test_cancellation_state_is_cleaned_up_after_success(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    write(root, "core.py", "def calculate(value):\n    return value + 8\n")

    run_id = start_scan(client, repo_id)
    assert wait_terminal(client, repo_id)["status"] == "completed"
    wait_idle(repo_id)

    assert (
        service_module.request_cancellation(repo_id, run_id)
        is CancellationOutcome.NO_ACTIVE_SCAN
    )
    assert service_module.is_scanning(repo_id) is False


def test_cancellation_state_is_cleaned_up_after_failure(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    write(root, "core.py", "def calculate(value):\n    return value + 9\n")

    def boom(*args, **kwargs):
        raise RuntimeError("staging failure")

    monkeypatch.setattr(service_module, "run_intelligence", boom)
    run_id = start_scan(client, repo_id)
    assert wait_terminal(client, repo_id)["status"] == "failed"
    wait_idle(repo_id)

    assert (
        service_module.request_cancellation(repo_id, run_id)
        is CancellationOutcome.NO_ACTIVE_SCAN
    )
    assert service_module.is_scanning(repo_id) is False


def test_cancelling_one_repository_does_not_affect_another(
    client: TestClient, tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root_a = build_repo(tmp_path, "a-repo")
    root_b = build_repo(tmp_path, "b-repo")
    repo_a = import_and_scan(client, root_a)
    repo_b = import_and_scan(client, root_b)
    id_a, id_b = int(repo_a["id"]), int(repo_b["id"])
    gen_a, gen_b = generation(settings, id_a), generation(settings, id_b)
    write(root_a, "core.py", "def calculate(value):\n    return value + 10\n")
    write(root_b, "core.py", "def calculate(value):\n    return value + 11\n")

    gate = Gate()
    pause_call(
        monkeypatch,
        service_module,
        "observe_file",
        gate,
        predicate=lambda rel_path, path: "a-repo" in str(path),
    )
    run_a = start_scan(client, id_a)
    assert gate.entered.wait(15)

    # B runs to completion while A is paused mid-discovery.
    start_scan(client, id_b)
    assert wait_terminal(client, id_b)["status"] == "completed"
    wait_idle(id_b)
    assert generation(settings, id_b) == gen_b + 1

    assert service_module.request_cancellation(id_a, run_a) is CancellationOutcome.ACCEPTED
    gate.release.set()
    wait_idle(id_a)

    assert generation(settings, id_a) == gen_a
    assert repo_status(settings, id_b) == "ready"
    assert repo_status(settings, id_a) == "ready"
    assert symbol_names(settings, id_b, "core.py") == ["calculate"]


# --------------------------------------------------------- repository states


def test_initial_scan_cancellation_leaves_error_status(
    client: TestClient, tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = build_repo(tmp_path, "initial-repo")
    repo = import_and_scan(client, root)  # ensure registered, then wipe the snapshot
    repo_id = int(repo["id"])
    # Simulate a repository that has never been successfully indexed.
    with closing(connect(settings.database_path)) as connection:
        connection.execute("DELETE FROM files WHERE repo_id = ?", (repo_id,))
        connection.execute("DELETE FROM directories WHERE repo_id = ?", (repo_id,))
        connection.execute(
            "UPDATE repos SET index_generation = 0, file_count = 0, last_indexed_at = NULL WHERE id = ?",
            (repo_id,),
        )
        connection.commit()

    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    assert (
        service_module.request_cancellation(repo_id, run_id)
        is CancellationOutcome.ACCEPTED
    )
    gate.release.set()
    wait_idle(repo_id)

    assert run_row(settings, run_id)["status"] == "cancelled"
    assert repo_status(settings, repo_id) == "error"
    assert generation(settings, repo_id) == 0


def test_cancelled_scan_cannot_overwrite_a_newer_generation(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    write(root, "core.py", "def calculate(value):\n    return value + 12\n")

    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    # A newer publication wins while this scan is still discovering.
    with closing(connect(settings.database_path)) as connection:
        connection.execute(
            "UPDATE repos SET index_generation = 2, status = 'ready' WHERE id = ?",
            (repo_id,),
        )
        connection.commit()

    assert (
        service_module.request_cancellation(repo_id, run_id)
        is CancellationOutcome.ACCEPTED
    )
    gate.release.set()
    wait_idle(repo_id)

    assert run_row(settings, run_id)["status"] == "cancelled"
    assert repo_status(settings, repo_id) == "ready"
    assert generation(settings, repo_id) == 2


def test_concurrent_scan_request_is_still_rejected_while_paused(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    second = client.post(f"/api/v1/repos/{repo_id}/scan")
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "scan_in_progress"

    service_module.request_cancellation(repo_id, run_id)
    gate.release.set()
    wait_idle(repo_id)
