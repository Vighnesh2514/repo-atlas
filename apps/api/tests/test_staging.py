"""Staging database lifecycle: schema, cleanup, startup sweep and logged failures."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import apply_migrations, connect
from app.indexer import staging as staging_module
from app.indexer.staging import staging_database, staging_path, sweep_staging
from app.main import create_app


def schema_objects(connection: sqlite3.Connection) -> set[tuple[str, str, str]]:
    rows = connection.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL"
    ).fetchall()
    return {(str(row[0]), str(row[1]), str(row[2])) for row in rows}


def main_database(settings: Settings) -> sqlite3.Connection:
    connection = connect(settings.database_path)
    apply_migrations(connection, settings.migrations_dir)
    return connection


def test_staging_schema_matches_main_schema(settings: Settings) -> None:
    with closing(main_database(settings)) as main:
        main_objects = schema_objects(main)
        main_versions = [row[0] for row in main.execute("SELECT version FROM schema_migrations")]

    with staging_database(settings, repo_id=1, run_id=1) as staged:
        staged_objects = schema_objects(staged)
        staged_versions = [row[0] for row in staged.execute("SELECT version FROM schema_migrations")]

    assert staged_objects == main_objects
    assert staged_versions == main_versions


def test_staging_pragmas_are_scratch_settings(settings: Settings) -> None:
    with staging_database(settings, repo_id=1, run_id=1) as staged:
        assert staged.execute("PRAGMA foreign_keys").fetchone()[0] == 0
        assert str(staged.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "off"


def test_staging_file_is_separate_from_main_database(settings: Settings) -> None:
    with closing(main_database(settings)) as main:
        main.execute("INSERT INTO repos (name, root_path) VALUES ('main-only', 'C:/main-only')")
        main.commit()

    with staging_database(settings, repo_id=1, run_id=1) as staged:
        staged_repos = staged.execute("SELECT COUNT(*) FROM repos").fetchone()[0]
        assert staged_repos == 0
        assert staging_path(settings, 1, 1) != settings.database_path


def test_staging_file_is_removed_after_success(settings: Settings) -> None:
    path = staging_path(settings, repo_id=2, run_id=5)
    with staging_database(settings, repo_id=2, run_id=5):
        assert path.exists()

    assert not path.exists()
    assert not Path(f"{path}-journal").exists()


def test_staging_file_is_removed_when_body_raises(settings: Settings) -> None:
    path = staging_path(settings, repo_id=2, run_id=6)

    with pytest.raises(RuntimeError, match="boom"):
        with staging_database(settings, repo_id=2, run_id=6):
            raise RuntimeError("boom")

    assert not path.exists()


def test_staging_file_is_removed_when_body_is_interrupted(settings: Settings) -> None:
    path = staging_path(settings, repo_id=2, run_id=7)

    with pytest.raises(KeyboardInterrupt):
        with staging_database(settings, repo_id=2, run_id=7):
            raise KeyboardInterrupt()

    assert not path.exists()


def test_stale_file_for_the_same_run_is_replaced(settings: Settings) -> None:
    path = staging_path(settings, repo_id=3, run_id=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not a database")

    with staging_database(settings, repo_id=3, run_id=1) as staged:
        assert staged.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0

    assert not path.exists()


def test_sweep_removes_orphans_and_sidecars_only(settings: Settings) -> None:
    directory = settings.staging_dir
    directory.mkdir(parents=True, exist_ok=True)
    orphan = directory / "repo-4-run-9.staging.db"
    orphan.write_bytes(b"x")
    (directory / "repo-4-run-9.staging.db-journal").write_bytes(b"x")
    (directory / "repo-4-run-9.staging.db-wal").write_bytes(b"x")
    unrelated = directory / "notes.txt"
    unrelated.write_text("keep me", encoding="utf-8")

    removed = sweep_staging(settings)

    assert removed == 3
    assert not orphan.exists()
    assert unrelated.read_text(encoding="utf-8") == "keep me"


def test_sweep_without_staging_directory_is_a_no_op(settings: Settings) -> None:
    assert not settings.staging_dir.exists()
    assert sweep_staging(settings) == 0


def test_startup_removes_staging_files_left_by_an_earlier_process(settings: Settings) -> None:
    settings.staging_dir.mkdir(parents=True, exist_ok=True)
    leftover = settings.staging_dir / "repo-7-run-3.staging.db"
    leftover.write_bytes(b"interrupted")

    with TestClient(create_app(settings)):
        assert not leftover.exists()


def test_cleanup_failure_is_logged_not_raised(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    original_unlink = Path.unlink

    def refuse(self: Path, *args, **kwargs) -> None:
        if self.name.startswith("repo-8-run-1.staging.db"):
            raise PermissionError("locked by another process")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse)
    caplog.set_level(logging.ERROR, logger=staging_module.logger.name)

    with staging_database(settings, repo_id=8, run_id=1) as staged:
        assert staged.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0

    records = [record for record in caplog.records if record.name == staging_module.logger.name]
    assert any(getattr(record, "event", None) == "staging_cleanup_failed" for record in records)
