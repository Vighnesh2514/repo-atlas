"""Startup, migration and schema integrity tests."""

from __future__ import annotations

import sqlite3
from contextlib import closing

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import apply_migrations, connect
from app.indexer.service import reconcile_interrupted_scans

EXPECTED_TABLES = {
    "schema_migrations",
    "repos",
    "index_runs",
    "files",
    "directories",
    "symbols",
    "edges",
    "code_chunks",
    "code_chunks_fts",
    "conversations",
    "messages",
    "settings",
}


def test_application_factory_stores_settings(app: FastAPI, settings: Settings) -> None:
    assert app.state.settings is settings


def test_startup_creates_database_and_schema(client: TestClient, settings: Settings) -> None:
    assert settings.database_path.exists()

    with closing(sqlite3.connect(settings.database_path)) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }

    assert EXPECTED_TABLES <= tables


def test_startup_records_migrations(client: TestClient, settings: Settings) -> None:
    with closing(sqlite3.connect(settings.database_path)) as connection:
        rows = connection.execute("SELECT version, name FROM schema_migrations").fetchall()

    assert rows == [
        (1, "0001_init"),
        (2, "0002_repository_explorer"),
        (3, "0003_code_intelligence"),
        (4, "0004_function_calls"),
        (5, "0005_runtime_coverage"),
    ]


def test_migrations_are_idempotent(settings: Settings) -> None:
    with closing(connect(settings.database_path)) as connection:
        assert apply_migrations(connection, settings.migrations_dir) == [1, 2, 3, 4, 5]
        assert apply_migrations(connection, settings.migrations_dir) == []


def test_migration_logging_does_not_collide_with_log_record_attributes(
    settings: Settings, caplog
) -> None:
    """Regression: `extra={"name": ...}` raised KeyError and aborted startup."""
    import logging

    with caplog.at_level(logging.INFO, logger="app.db.connection"):
        with closing(connect(settings.database_path)) as connection:
            assert apply_migrations(connection, settings.migrations_dir) == [1, 2, 3, 4, 5]

    assert any(record.message == "migration_applied" for record in caplog.records)


def test_fts_index_stays_in_sync_with_chunks(client: TestClient, settings: Settings) -> None:
    with closing(connect(settings.database_path)) as connection:
        connection.execute(
            "INSERT INTO repos (id, name, root_path) VALUES (1, 'fixture', 'C:/fixture')"
        )
        connection.execute(
            """
            INSERT INTO files (id, repo_id, rel_path, dir_path, name, ext, language)
            VALUES (1, 1, 'src/app.py', 'src', 'app.py', '.py', 'python')
            """
        )
        connection.execute(
            """
            INSERT INTO code_chunks (id, repo_id, file_id, start_line, end_line, text, chunk_hash)
            VALUES (1, 1, 1, 1, 3, 'def greet(): return "hello"', 'hash')
            """
        )
        connection.commit()

        hits = connection.execute(
            "SELECT rowid FROM code_chunks_fts WHERE code_chunks_fts MATCH 'greet'"
        ).fetchall()
        assert [row["rowid"] for row in hits] == [1]

        connection.execute("DELETE FROM code_chunks WHERE id = 1")
        connection.commit()

        remaining = connection.execute(
            "SELECT rowid FROM code_chunks_fts WHERE code_chunks_fts MATCH 'greet'"
        ).fetchall()
        assert remaining == []


def test_connection_survives_threadpool_handoff(settings: Settings) -> None:
    """FastAPI may create, use and close a request connection on different threads."""
    import threading

    with closing(connect(settings.database_path)) as connection:
        connection.execute("CREATE TABLE handoff (id INTEGER PRIMARY KEY)")

        errors: list[BaseException] = []

        def use_in_worker() -> None:
            try:
                connection.execute("INSERT INTO handoff (id) VALUES (1)")
                connection.commit()
            except BaseException as exc:  # pragma: no cover - failure path
                errors.append(exc)

        worker = threading.Thread(target=use_in_worker)
        worker.start()
        worker.join()

        assert not errors
        count = connection.execute("SELECT COUNT(*) FROM handoff").fetchone()[0]
        assert count == 1


def test_interrupted_scans_are_failed_on_startup(
    client: TestClient, settings: Settings
) -> None:
    with closing(connect(settings.database_path)) as connection:
        connection.execute(
            "INSERT INTO repos (id, name, root_path, status) VALUES (5, 'stale', 'C:/stale', 'indexing')"
        )
        connection.execute(
            "INSERT INTO index_runs (id, repo_id, status) VALUES (7, 5, 'running')"
        )
        connection.commit()

        assert reconcile_interrupted_scans(connection) == 1

        run = connection.execute(
            "SELECT status, error_message FROM index_runs WHERE id = 7"
        ).fetchone()
        repo = connection.execute("SELECT status FROM repos WHERE id = 5").fetchone()

    assert run["status"] == "failed"
    assert "restart" in run["error_message"].lower()
    assert repo["status"] == "error"

