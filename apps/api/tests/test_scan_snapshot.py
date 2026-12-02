"""A successful scan publishes one complete, self-consistent snapshot."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import connect
from tests.helpers import import_and_scan


def scalar(connection: sqlite3.Connection, sql: str, params: tuple[object, ...] = ()) -> int:
    return int(connection.execute(sql, params).fetchone()[0])


def test_successful_scan_publishes_complete_snapshot(
    client: TestClient, sample_repo: Path, settings: Settings
) -> None:
    repo_id = int(import_and_scan(client, sample_repo)["id"])

    with closing(connect(settings.database_path)) as connection:
        repo = connection.execute("SELECT * FROM repos WHERE id = ?", (repo_id,)).fetchone()
        assert repo["status"] == "ready"
        assert repo["file_count"] == scalar(
            connection, "SELECT COUNT(*) FROM files WHERE repo_id = ?", (repo_id,)
        )
        assert repo["directory_count"] == scalar(
            connection,
            "SELECT COUNT(*) FROM directories WHERE repo_id = ? AND rel_path <> ''",
            (repo_id,),
        )
        assert repo["supported_file_count"] == scalar(
            connection,
            "SELECT COUNT(*) FROM files WHERE repo_id = ? AND language IS NOT NULL",
            (repo_id,),
        )
        assert repo["total_size_bytes"] == scalar(
            connection,
            "SELECT COALESCE(SUM(size_bytes), 0) FROM files WHERE repo_id = ?",
            (repo_id,),
        )
        assert repo["symbol_count"] == scalar(
            connection, "SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_id,)
        )
        assert repo["import_count"] == scalar(
            connection,
            "SELECT COUNT(*) FROM edges WHERE repo_id = ? AND kind IN ('imports', 're_exports')",
            (repo_id,),
        )
        assert repo["dependency_count"] == scalar(
            connection,
            """
            SELECT COUNT(DISTINCT dst_file_id) FROM edges
            WHERE repo_id = ? AND status = 'resolved' AND dst_file_id IS NOT NULL
            """,
            (repo_id,),
        )

        assert scalar(
            connection,
            "SELECT COUNT(*) FROM files WHERE repo_id = ? AND parse_status = 'pending'",
            (repo_id,),
        ) == 0
        assert scalar(
            connection,
            """
            SELECT COUNT(*) FROM files
            WHERE repo_id = ? AND language IS NOT NULL AND skip_reason IS NULL
              AND content_hash IS NULL
            """,
            (repo_id,),
        ) == 0
        assert scalar(
            connection,
            """
            SELECT COUNT(*) FROM files f
            WHERE f.repo_id = ? AND f.symbol_count <> (
                SELECT COUNT(*) FROM symbols s WHERE s.file_id = f.id
            )
            """,
            (repo_id,),
        ) == 0

        run = connection.execute(
            "SELECT * FROM index_runs WHERE repo_id = ? ORDER BY id DESC LIMIT 1",
            (repo_id,),
        ).fetchone()
        assert run["status"] == "completed"
        assert run["files_indexed"] == repo["file_count"]
