"""Run-level intelligence counters are persisted with the published snapshot."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import connect
from app.indexer import intelligence as intelligence_module
from app.indexer import publication as publication_module
from app.indexer import service as service_module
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


def build_repo(root: Path, extra: int = 1) -> None:
    write(root, "core.py", "def calculate(v):\n    return v + 1\n")
    write(root, "a.py", "from core import calculate\n\ndef use():\n    return calculate(1)\n")
    write(
        root,
        "b.py",
        "from a import use\n\ndef more():\n    return use()\n",
    )
    for index in range(extra - 1):
        write(
            root,
            f"extra_{index}.py",
            f"def extra_{index}(v):\n    return v\n",
        )
    write(root, "README.md", "# stats repo\n")


def counters(settings: Settings, run_id: int) -> dict[str, object]:
    row = query(
        settings,
        """
        SELECT status, files_parsed, files_parse_failed, symbols_extracted,
               imports_extracted, dependencies_resolved
        FROM index_runs WHERE id = ?
        """,
        (run_id,),
    )[0]
    return dict(row)


def db_counts(connection, repo_id: int, run_id: int) -> dict[str, int]:
    return {
        "symbols": int(
            connection.execute(
                "SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_id,)
            ).fetchone()[0]
        ),
        "imports": int(
            connection.execute(
                "SELECT COUNT(*) FROM edges WHERE repo_id = ? AND kind IN ('imports','re_exports')",
                (repo_id,),
            ).fetchone()[0]
        ),
        "resolved": int(
            connection.execute(
                "SELECT COUNT(*) FROM edges WHERE repo_id = ? "
                "AND kind IN ('imports','re_exports') AND status = 'resolved'",
                (repo_id,),
            ).fetchone()[0]
        ),
        "run_symbols": int(
            connection.execute(
                """
                SELECT COUNT(*) FROM symbols s JOIN files f ON f.id = s.file_id
                WHERE f.repo_id = ? AND f.index_run_id = ?
                """,
                (repo_id, run_id),
            ).fetchone()[0]
        ),
    }


def scan(client: TestClient, repo_id: int) -> int:
    return start_scan(client, repo_id)


@pytest.fixture
def indexed(client: TestClient, tmp_path: Path, settings: Settings):
    root = tmp_path / "stats-repo"
    build_repo(root)
    repo = import_and_scan(client, root)
    return client, int(repo["id"]), root, settings


def test_initial_scan_persists_all_five_counters(indexed) -> None:
    client, repo_id, _root, settings = indexed
    run = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
    row = counters(settings, int(run["id"]))

    assert row["status"] == "completed"
    assert row["files_parsed"] == 3
    assert row["files_parse_failed"] == 0
    with closing(connect(settings.database_path)) as connection:
        counts = db_counts(connection, repo_id, int(run["id"]))
    assert row["symbols_extracted"] == counts["symbols"] == counts["run_symbols"] == 3
    assert row["imports_extracted"] == counts["imports"] == 2
    assert row["dependencies_resolved"] == counts["resolved"] == 2


def test_parse_failures_are_counted(indexed, monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo_id, root, settings = indexed
    original = intelligence_module._parse_file

    def flaky(connection, **kwargs):
        if kwargs["row"]["rel_path"] == "core.py":
            raise RuntimeError("simulated parse persistence failure")
        return original(connection, **kwargs)

    monkeypatch.setattr(intelligence_module, "_parse_file", flaky)
    write(root, "core.py", "def calculate(v):\n    return v + 2\n")
    rescan(client, repo_id)
    run = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
    row = counters(settings, int(run["id"]))

    assert row["status"] == "completed"
    assert row["files_parse_failed"] == 1
    assert row["files_parsed"] == 0
    assert int(row["symbols_extracted"]) == 0


def test_statistics_accumulate_across_intelligence_pages(
    client: TestClient, tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "paged-repo"
    build_repo(root, extra=3)
    monkeypatch.setattr(intelligence_module, "PAGE_SIZE", 1)

    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    run = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
    row = counters(settings, int(run["id"]))

    assert row["files_parsed"] == 5
    with closing(connect(settings.database_path)) as connection:
        counts = db_counts(connection, repo_id, int(run["id"]))
    assert row["symbols_extracted"] == counts["symbols"] == 5
    assert row["imports_extracted"] == 2


def test_unchanged_rescan_reports_zero_work(indexed) -> None:
    client, repo_id, _root, settings = indexed
    rescan(client, repo_id)
    run = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
    row = counters(settings, int(run["id"]))

    assert row["status"] == "completed"
    assert row["files_parsed"] == 0
    assert row["files_parse_failed"] == 0
    assert row["symbols_extracted"] == 0
    assert row["imports_extracted"] == 0
    assert row["dependencies_resolved"] == 0


def test_modified_scan_reports_only_reparsed_work(indexed) -> None:
    client, repo_id, root, settings = indexed
    write(root, "core.py", "def calculate(v):\n    return v + 3\n\ndef extra():\n    return 0\n")
    rescan(client, repo_id)
    run = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
    run_id = int(run["id"])
    row = counters(settings, run_id)

    assert row["files_parsed"] == 1
    with closing(connect(settings.database_path)) as connection:
        counts = db_counts(connection, repo_id, run_id)
    assert row["symbols_extracted"] == counts["run_symbols"] == 2
    assert int(row["imports_extracted"]) == 0
    assert int(row["dependencies_resolved"]) == 0


def test_failed_publication_does_not_persist_statistics(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    before = client.get(f"/api/v1/repos/{repo_id}").json()["index_generation"]
    write(root, "core.py", "def calculate(v):\n    return v + 4\n")

    def boom(*args, **kwargs):
        raise RuntimeError("simulated publication failure")

    monkeypatch.setattr(publication_module, "_insert_edges", boom)
    run_id = scan(client, repo_id)
    wait_terminal(client, repo_id)
    wait_idle(repo_id)

    row = counters(settings, run_id)
    assert row["status"] == "failed"
    assert row["files_parsed"] == 0
    assert row["symbols_extracted"] == 0
    assert client.get(f"/api/v1/repos/{repo_id}").json()["index_generation"] == before


def test_cancelled_scan_does_not_persist_statistics(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    before = client.get(f"/api/v1/repos/{repo_id}").json()["index_generation"]
    write(root, "core.py", "def calculate(v):\n    return v + 5\n")

    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = scan(client, repo_id)
    assert gate.entered.wait(15)
    assert (
        client.post(
            f"/api/v1/repos/{repo_id}/scan/cancel", json={"run_id": run_id}
        ).status_code
        == 202
    )
    gate.release.set()
    wait_idle(repo_id)

    row = counters(settings, run_id)
    assert row["status"] == "cancelled"
    assert row["files_parsed"] == 0
    assert row["symbols_extracted"] == 0
    assert client.get(f"/api/v1/repos/{repo_id}").json()["index_generation"] == before


def test_post_publication_failure_keeps_counters(
    indexed, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo_id, root, settings = indexed
    write(root, "core.py", "def calculate(v):\n    return v + 6\n\ndef later():\n    return 1\n")

    def boom(*args, **kwargs):
        raise RuntimeError("config store failure")

    monkeypatch.setattr(service_module, "_store_config_hashes", boom)
    rescan(client, repo_id)
    run = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
    run_id = int(run["id"])
    row = counters(settings, run_id)

    assert row["status"] == "completed"
    assert row["files_parsed"] == 1
    with closing(connect(settings.database_path)) as connection:
        counts = db_counts(connection, repo_id, run_id)
    assert row["symbols_extracted"] == counts["run_symbols"] == 2
