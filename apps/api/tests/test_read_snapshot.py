"""Reader snapshots: a request sees one published generation, never a mixture."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.core.config import Settings
from app.db import session as session_module
from app.db.session import get_db
from app.indexer import publication as publication_module
from app.indexer.publication import publish
from app.indexer.staging import staging_database, staging_path
from app.main import create_app
from tests.helpers import wait_for_scan
from tests.test_publication import (
    TS_INITIAL,
    add_repo,
    add_run,
    computed_aggregates,
    open_main,
    stage,
    stage_directories,
    write_files,
)

SNAPSHOT_SQL = "SELECT index_generation FROM repos WHERE id = ?"
COUNTS_SQL = {
    "files": "SELECT COUNT(*) FROM files WHERE repo_id = ?",
    "symbols": "SELECT COUNT(*) FROM symbols WHERE repo_id = ?",
    "chunks": "SELECT COUNT(*) FROM code_chunks WHERE repo_id = ?",
    "edges": "SELECT COUNT(*) FROM edges WHERE repo_id = ?",
}


def make_request(app: FastAPI, method: str = "GET") -> Request:
    return Request({"type": "http", "method": method, "headers": [], "app": app})


def counts(connection: sqlite3.Connection, repo_id: int) -> dict[str, int]:
    return {
        name: int(connection.execute(sql, (repo_id,)).fetchone()[0])
        for name, sql in COUNTS_SQL.items()
    }


def generation(connection: sqlite3.Connection, repo_id: int) -> int:
    return int(connection.execute(SNAPSHOT_SQL, (repo_id,)).fetchone()[0])


def publish_snapshot(
    main: sqlite3.Connection,
    settings: Settings,
    repo_id: int,
    root: Path,
    *,
    baseline: int,
    files: dict[str, str],
    known_paths: list[str],
    directories: list[str],
    deleted: list[str] | None = None,
) -> int:
    run_id = add_run(main, repo_id)
    with staging_database(settings, repo_id, run_id) as staged:
        stage(staged, settings, repo_id, run_id, root, files=files, known_paths=known_paths)
        stage_directories(staged, repo_id, directories)
        staged.commit()
        publish(
            main,
            staging_path(settings, repo_id, run_id),
            repo_id=repo_id,
            run_id=run_id,
            baseline_generation=baseline,
            deleted_paths=deleted or [],
        )
    return run_id


class RecordingConnection:
    """Forwards to a real connection and records transaction lifecycle calls."""

    def __init__(self, real: sqlite3.Connection) -> None:
        self._real = real
        self.statements: list[str] = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.in_transaction_at_close: bool | None = None

    def execute(self, sql: str, *parameters):
        self.statements.append(sql)
        return self._real.execute(sql, *parameters)

    def commit(self) -> None:
        self.commits += 1
        self._real.commit()

    def rollback(self) -> None:
        self.rollbacks += 1
        self._real.rollback()

    @property
    def in_transaction(self) -> bool:
        return self._real.in_transaction

    def close(self) -> None:
        self.in_transaction_at_close = self._real.in_transaction
        self.closed = True
        self._real.close()

    def __getattr__(self, name: str):
        return getattr(self._real, name)


@pytest.fixture
def recording(settings: Settings, app: FastAPI, monkeypatch: pytest.MonkeyPatch):
    created: list[RecordingConnection] = []
    original = session_module.connect

    def factory(path: Path) -> RecordingConnection:
        recorder = RecordingConnection(original(path))
        created.append(recorder)
        return recorder  # type: ignore[return-value]

    monkeypatch.setattr(session_module, "connect", factory)
    return created


def drain(generator: Iterator) -> None:
    try:
        next(generator)
    except StopIteration:
        pass


# --------------------------------------------------------------- dependency unit


def test_get_starts_a_read_transaction(app: FastAPI, recording: list[RecordingConnection]) -> None:
    generator = get_db(make_request(app, "GET"))
    connection = next(generator)

    assert connection.in_transaction is True
    assert connection.statements[0] == "BEGIN"

    connection.execute("SELECT 1")
    drain(generator)

    assert connection.commits == 1
    assert connection.in_transaction_at_close is False
    assert connection.closed is True


def test_head_also_starts_a_read_transaction(
    app: FastAPI, recording: list[RecordingConnection]
) -> None:
    generator = get_db(make_request(app, "HEAD"))
    connection = next(generator)

    assert connection.statements[0] == "BEGIN"
    drain(generator)
    assert connection.commits == 1


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_write_methods_open_no_transaction(
    app: FastAPI, recording: list[RecordingConnection], method: str
) -> None:
    generator = get_db(make_request(app, method))
    connection = next(generator)

    assert "BEGIN" not in connection.statements
    assert connection.in_transaction is False
    drain(generator)
    assert connection.in_transaction_at_close is False


def test_exception_rolls_back_and_closes(
    app: FastAPI, recording: list[RecordingConnection]
) -> None:
    generator = get_db(make_request(app, "GET"))
    connection = next(generator)
    connection.execute("SELECT 1")

    with pytest.raises(RuntimeError, match="boom"):
        generator.throw(RuntimeError("boom"))

    assert connection.rollbacks == 1
    assert connection.commits == 0
    assert connection.in_transaction_at_close is False
    assert connection.closed is True


def test_write_request_exception_rolls_back_open_work(
    app: FastAPI, recording: list[RecordingConnection]
) -> None:
    generator = get_db(make_request(app, "POST"))
    connection = next(generator)
    connection.execute("CREATE TEMP TABLE scratch (n INTEGER)")
    connection.execute("INSERT INTO scratch VALUES (1)")

    with pytest.raises(RuntimeError):
        generator.throw(RuntimeError("boom"))

    assert connection.rollbacks == 1
    assert connection.in_transaction_at_close is False


# --------------------------------------------------------------- snapshot reader


def test_reader_keeps_its_generation_across_a_publication(
    settings: Settings, app: FastAPI, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    main = open_main(settings)
    try:
        repo_id = add_repo(main, "snapshot")
        publish_snapshot(
            main, settings, repo_id, root,
            baseline=0, files=TS_INITIAL, known_paths=list(TS_INITIAL), directories=["", "src"],
        )

        reader_generator = get_db(make_request(app, "GET"))
        reader = next(reader_generator)
        before_generation = generation(reader, repo_id)
        before_counts = counts(reader, repo_id)
        assert before_generation == 1

        changed = {"src/b.ts": "export function v2() { return 2; }\nexport function extra() { return 3; }\n"}
        write_files(root, changed)
        publish_snapshot(
            main, settings, repo_id, root,
            baseline=1, files=changed, known_paths=list(TS_INITIAL), directories=["", "src"],
        )

        assert generation(reader, repo_id) == before_generation
        assert counts(reader, repo_id) == before_counts

        drain(reader_generator)
    finally:
        main.close()

    fresh = open_main(settings)
    try:
        assert generation(fresh, repo_id) == 2
        after_counts = counts(fresh, repo_id)
        assert after_counts["symbols"] > before_counts["symbols"]
        assert after_counts["files"] == before_counts["files"]
    finally:
        fresh.close()


def test_reader_and_new_reader_see_consistent_aggregates(
    settings: Settings, app: FastAPI, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    main = open_main(settings)
    try:
        repo_id = add_repo(main, "aggregates")
        publish_snapshot(
            main, settings, repo_id, root,
            baseline=0, files=TS_INITIAL, known_paths=list(TS_INITIAL), directories=["", "src"],
        )
        expected = computed_aggregates(main, repo_id)

        reader_generator = get_db(make_request(app, "GET"))
        reader = next(reader_generator)
        reader_counts = counts(reader, repo_id)
        assert reader_counts["files"] == expected["files"]
        assert reader_counts["symbols"] == expected["symbols"]
        assert reader_counts["edges"] == expected["imports"]

        repo_row = reader.execute(
            "SELECT file_count, symbol_count, import_count, dependency_count FROM repos WHERE id = ?",
            (repo_id,),
        ).fetchone()
        assert int(repo_row["file_count"]) == reader_counts["files"]
        assert int(repo_row["symbol_count"]) == reader_counts["symbols"]
        assert int(repo_row["import_count"]) == reader_counts["edges"]
        assert int(repo_row["dependency_count"]) == expected["dependencies"]
        drain(reader_generator)
    finally:
        main.close()


def test_rollback_never_exposes_partial_publication(
    settings: Settings, app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    main = open_main(settings)
    try:
        repo_id = add_repo(main, "rollback")
        publish_snapshot(
            main, settings, repo_id, root,
            baseline=0, files=TS_INITIAL, known_paths=list(TS_INITIAL), directories=["", "src"],
        )

        reader_generator = get_db(make_request(app, "GET"))
        reader = next(reader_generator)
        before = counts(reader, repo_id)
        before_generation = generation(reader, repo_id)

        changed = {"src/b.ts": "export function broken() { return 0; }\n"}
        write_files(root, changed)

        def boom(*args, **kwargs):
            raise RuntimeError("injected mid-publication")

        monkeypatch.setattr(publication_module, "_insert_edges", boom)
        with pytest.raises(RuntimeError, match="injected"):
            publish_snapshot(
                main, settings, repo_id, root,
                baseline=1, files=changed, known_paths=list(TS_INITIAL), directories=["", "src"],
            )

        assert generation(reader, repo_id) == before_generation
        assert counts(reader, repo_id) == before
        drain(reader_generator)
    finally:
        main.close()

    fresh = open_main(settings)
    try:
        assert generation(fresh, repo_id) == before_generation
        assert counts(fresh, repo_id) == before
    finally:
        fresh.close()


# --------------------------------------------------------------- end to end route


def test_multi_query_request_is_isolated_from_a_concurrent_publication(
    settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    main = open_main(settings)
    repo_id = add_repo(main, "concurrent")

    app = create_app(settings)
    started = threading.Event()
    proceed = threading.Event()
    observed: dict[str, object] = {}

    @app.get("/_test/snapshot")
    def snapshot_view(db: sqlite3.Connection = Depends(get_db)) -> dict[str, object]:
        observed["generation_before"] = generation(db, repo_id)
        observed["counts_before"] = counts(db, repo_id)
        started.set()
        assert proceed.wait(10), "publisher was not triggered"
        observed["generation_after"] = generation(db, repo_id)
        observed["counts_after"] = counts(db, repo_id)
        return {"ok": True}

    try:
        with TestClient(app) as client:
            publish_snapshot(
                main, settings, repo_id, root,
                baseline=0, files=TS_INITIAL, known_paths=list(TS_INITIAL), directories=["", "src"],
            )

            outcome: dict[str, object] = {}

            def call_route() -> None:
                outcome["response"] = client.get("/_test/snapshot")

            worker = threading.Thread(target=call_route)
            worker.start()
            assert started.wait(10), "reader never started"
            changed = {"src/b.ts": "export function concurrent() { return 1; }\n"}
            write_files(root, changed)
            publish_snapshot(
                main, settings, repo_id, root,
                baseline=1, files=changed, known_paths=list(TS_INITIAL), directories=["", "src"],
            )
            proceed.set()
            worker.join(10)

            assert not worker.is_alive()
            assert outcome["response"].status_code == 200
            assert observed["generation_before"] == observed["generation_after"] == 1
            assert observed["counts_before"] == observed["counts_after"]

            fresh = client.get(f"/api/v1/repos/{repo_id}").json()
            assert fresh["index_generation"] == 2
    finally:
        main.close()


# --------------------------------------------------------------- write endpoints


def test_write_endpoints_still_work(client: TestClient, sample_repo: Path) -> None:
    created = client.post("/api/v1/repos", json={"path": str(sample_repo)})
    assert created.status_code == 201, created.text
    repo_id = created.json()["id"]

    scan = client.post(f"/api/v1/repos/{repo_id}/scan")
    assert scan.status_code == 202, scan.text
    assert wait_for_scan(client, repo_id)["status"] == "completed"

    removed = client.delete(f"/api/v1/repos/{repo_id}")
    assert removed.status_code == 204
    assert client.get(f"/api/v1/repos/{repo_id}").status_code == 404


def test_get_error_does_not_poison_later_requests(client: TestClient) -> None:
    assert client.get("/api/v1/repos/999/graph").status_code == 404
    assert client.get("/api/v1/repos").status_code == 200
    assert client.get("/api/v1/repos/999/graph").status_code == 404
    assert client.get("/api/v1/repos").status_code == 200
