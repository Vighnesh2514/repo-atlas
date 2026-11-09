"""Migration 0002 must upgrade an existing Phase 1 database without data loss."""

from __future__ import annotations

import shutil
from contextlib import closing
from pathlib import Path

from app.db.connection import apply_migrations, connect

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "app" / "db" / "migrations"


def test_0002_upgrades_existing_database_in_place(tmp_path: Path) -> None:
    stage = tmp_path / "stage"
    stage.mkdir()
    shutil.copy(MIGRATIONS_DIR / "0001_init.sql", stage / "0001_init.sql")

    database = tmp_path / "upgrade.db"

    with closing(connect(database)) as connection:
        assert apply_migrations(connection, stage) == [1]
        connection.execute(
            "INSERT INTO repos (id, name, root_path, status) VALUES (1, 'legacy', 'C:/legacy', 'ready')"
        )
        connection.execute(
            "INSERT INTO files (repo_id, rel_path, dir_path, name) VALUES (1, 'old.ts', '', 'old.ts')"
        )
        connection.commit()

        assert apply_migrations(connection, MIGRATIONS_DIR) == [2]

        repo = connection.execute(
            "SELECT name, status, file_count, directory_count FROM repos WHERE id = 1"
        ).fetchone()
        assert repo["name"] == "legacy"
        assert repo["status"] == "ready"
        assert repo["file_count"] == 0

        file_row = connection.execute(
            "SELECT rel_path, skip_reason FROM files WHERE repo_id = 1"
        ).fetchone()
        assert file_row["rel_path"] == "old.ts"
        assert file_row["skip_reason"] is None

        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert "directories" in tables

        versions = [
            row[0] for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
        assert versions == [1, 2]
