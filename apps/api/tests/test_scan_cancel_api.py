"""Cancellation API: run identity, status codes, races and isolation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import repos as repos_api
from app.core.config import Settings
from app.db.connection import connect
from app.indexer import service as service_module
from app.indexer.cancellation import CancellationOutcome
from tests.helpers import import_and_scan
from tests.test_publication import assert_integrity
from tests.test_scan_cancellation import (
    Gate,
    build_repo,
    generation,
    pause_call,
    run_row,
    start_scan,
    staging_leftovers,
    wait_idle,
    wait_terminal,
)


def cancel(client: TestClient, repo_id: int, run_id: int):
    return client.post(
        f"/api/v1/repos/{repo_id}/scan/cancel", json={"run_id": run_id}
    )


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def scanned(client: TestClient, tmp_path: Path, settings: Settings):
    root = build_repo(tmp_path)
    repo = import_and_scan(client, root)
    return client, int(repo["id"]), root, settings


def test_cancel_active_scan_returns_202_and_cancels(scanned, monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo_id, root, settings = scanned
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 20\n")

    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    response = cancel(client, repo_id, run_id)

    assert response.status_code == 202, response.text
    assert response.json() == {"status": "cancelling", "repo_id": repo_id, "run_id": run_id}

    gate.release.set()
    wait_idle(repo_id)
    assert run_row(settings, run_id)["status"] == "cancelled"
    assert generation(settings, repo_id) == before_generation
    assert staging_leftovers(settings) == []
    with closing(connect(settings.database_path)) as connection:
        assert_integrity(connection)


def test_repeated_cancellation_returns_202(scanned, monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo_id, root, settings = scanned
    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    first = cancel(client, repo_id, run_id)
    second = cancel(client, repo_id, run_id)

    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()

    gate.release.set()
    wait_idle(repo_id)
    assert run_row(settings, run_id)["status"] == "cancelled"


def test_no_active_scan_returns_409(scanned) -> None:
    client, repo_id, _root, _settings = scanned

    response = cancel(client, repo_id, 1)

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "no_active_scan"
    assert "No active scan" in error["message"]


def test_unknown_repository_returns_404(client: TestClient) -> None:
    response = cancel(client, 99999, 1)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "repository_not_found"


def test_cancellation_during_publication_returns_409(
    scanned, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = scanned
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 21\n")

    gate = Gate()
    original_publish = service_module.publish

    def paused_publish(*args, **kwargs):
        gate.entered.set()
        if not gate.release.wait(15):
            raise AssertionError("publication was never released")
        return original_publish(*args, **kwargs)

    monkeypatch.setattr(service_module, "publish", paused_publish)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    response = cancel(client, repo_id, run_id)

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "scan_cancellation_too_late"
    assert "Publication has started" in error["message"]

    gate.release.set()
    wait_idle(repo_id)
    run = wait_terminal(client, repo_id)
    assert run["status"] == "completed"
    assert generation(settings, repo_id) == before_generation + 1


def test_completed_scan_cannot_be_cancelled(scanned) -> None:
    client, repo_id, root, settings = scanned
    write(root, "core.py", "def calculate(value):\n    return value + 22\n")
    run_id = start_scan(client, repo_id)
    run = wait_terminal(client, repo_id)
    wait_idle(repo_id)
    assert run["status"] == "completed"
    generation_after_scan = generation(settings, repo_id)

    response = cancel(client, repo_id, run_id)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_active_scan"
    assert run_row(settings, run_id)["status"] == "completed"
    assert generation(settings, repo_id) == generation_after_scan


def test_two_simultaneous_cancellation_requests(
    scanned, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, _root, settings = scanned
    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: cancel(client, repo_id, run_id), range(2)))

    assert [response.status_code for response in responses] == [202, 202]
    for response in responses:
        assert response.json() == {
            "status": "cancelling",
            "repo_id": repo_id,
            "run_id": run_id,
        }

    gate.release.set()
    wait_idle(repo_id)
    assert run_row(settings, run_id)["status"] == "cancelled"


def test_old_run_cannot_cancel_a_new_scan(scanned, monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo_id, _root, settings = scanned

    gate_a = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate_a)
    run_a = start_scan(client, repo_id)
    assert gate_a.entered.wait(15)
    assert cancel(client, repo_id, run_a).status_code == 202
    gate_a.release.set()
    wait_idle(repo_id)
    assert run_row(settings, run_a)["status"] == "cancelled"

    gate_b = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate_b)
    run_b = start_scan(client, repo_id)
    assert gate_b.entered.wait(15)
    assert run_b != run_a

    stale = cancel(client, repo_id, run_a)

    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "stale_scan_run"
    assert service_module.is_scanning(repo_id) is True
    assert run_row(settings, run_b)["status"] == "running"

    accepted = cancel(client, repo_id, run_b)
    assert accepted.status_code == 202

    gate_b.release.set()
    wait_idle(repo_id)
    assert run_row(settings, run_b)["status"] == "cancelled"


def test_run_id_from_another_repository_is_rejected(
    client: TestClient, tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root_a = build_repo(tmp_path, "a-repo")
    root_b = build_repo(tmp_path, "b-repo")
    repo_a = import_and_scan(client, root_a)
    repo_b = import_and_scan(client, root_b)
    id_a, id_b = int(repo_a["id"]), int(repo_b["id"])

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

    # B has no active scan: A's run id is just an unknown run.
    wrong_repo = cancel(client, id_b, run_a)
    assert wrong_repo.status_code == 409
    assert wrong_repo.json()["error"]["code"] == "no_active_scan"
    assert service_module.is_scanning(id_a) is True

    # Give B its own active scan and retry A's run id against it.
    gate_b = Gate()
    pause_call(
        monkeypatch,
        service_module,
        "observe_file",
        gate_b,
        predicate=lambda rel_path, path: "b-repo" in str(path),
    )
    run_b = start_scan(client, id_b)
    assert gate_b.entered.wait(15)

    stale = cancel(client, id_b, run_a)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "stale_scan_run"
    assert service_module.is_scanning(id_a) is True
    assert service_module.is_scanning(id_b) is True

    assert cancel(client, id_b, run_b).status_code == 202
    assert cancel(client, id_a, run_a).status_code == 202
    gate.release.set()
    gate_b.release.set()
    wait_idle(id_a)
    wait_idle(id_b)
    assert run_row(settings, run_a)["status"] == "cancelled"
    assert run_row(settings, run_b)["status"] == "cancelled"


def test_repository_deleted_between_check_and_cancellation(
    scanned, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, _root, _settings = scanned

    def delete_then_report_no_scan(requested_repo_id: int, run_id: int):
        with closing(connect(settings.database_path)) as connection:
            connection.execute("DELETE FROM repos WHERE id = ?", (requested_repo_id,))
            connection.commit()
        return CancellationOutcome.NO_ACTIVE_SCAN

    monkeypatch.setattr(repos_api, "request_cancellation", delete_then_report_no_scan)

    response = cancel(client, repo_id, 1)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "repository_not_found"


def test_repository_deleted_during_active_cancellation(
    scanned, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, _root, _settings = scanned
    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    start_scan(client, repo_id)
    assert gate.entered.wait(15)

    assert client.delete(f"/api/v1/repos/{repo_id}").status_code == 204

    response = cancel(client, repo_id, 1)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "repository_not_found"

    gate.release.set()
    wait_idle(repo_id)
    assert client.get(f"/api/v1/repos/{repo_id}").status_code == 404


def test_missing_or_invalid_run_id_is_rejected(scanned) -> None:
    client, repo_id, _root, _settings = scanned

    missing = client.post(f"/api/v1/repos/{repo_id}/scan/cancel", json={})
    zero = cancel(client, repo_id, 0)
    negative = cancel(client, repo_id, -5)
    wrong_type = client.post(
        f"/api/v1/repos/{repo_id}/scan/cancel", json={"run_id": "abc"}
    )

    assert missing.status_code == 422
    assert zero.status_code == 422
    assert negative.status_code == 422
    assert wrong_type.status_code == 422


def test_invalid_repository_id(client: TestClient) -> None:
    malformed = client.post(
        "/api/v1/repos/not-a-number/scan/cancel", json={"run_id": 1}
    )
    negative = client.post("/api/v1/repos/-1/scan/cancel", json={"run_id": 1})

    assert malformed.status_code == 422
    assert negative.status_code == 404
    assert negative.json()["error"]["code"] == "repository_not_found"


def test_concurrent_scan_rejection_is_unchanged(scanned, monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo_id, _root, _settings = scanned
    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    second = client.post(f"/api/v1/repos/{repo_id}/scan")
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "scan_in_progress"

    assert cancel(client, repo_id, run_id).status_code == 202
    gate.release.set()
    wait_idle(repo_id)


def test_accepted_cancel_does_not_change_generation_until_worker_stops(
    scanned, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = scanned
    before_generation = generation(settings, repo_id)
    write(root, "core.py", "def calculate(value):\n    return value + 25\n")

    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)

    response = cancel(client, repo_id, run_id)
    assert response.status_code == 202
    assert generation(settings, repo_id) == before_generation

    gate.release.set()
    wait_idle(repo_id)
    assert generation(settings, repo_id) == before_generation
