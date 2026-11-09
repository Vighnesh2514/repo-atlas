"""SQLite connection factory and numbered migration runner.

The database is derived data: deleting ``<repo>/data/atlas.db`` and re-indexing
is always a safe recovery path (docs/DATABASE.md §5).
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

logger = logging.getLogger(__name__)

_PRAGMAS = (
    "PRAGMA journal_mode = WAL",
    "PRAGMA foreign_keys = ON",
    "PRAGMA synchronous = NORMAL",
    "PRAGMA busy_timeout = 5000",
    "PRAGMA temp_store = MEMORY",
    "PRAGMA cache_size = -20000",
)


def connect(database_path: Path) -> sqlite3.Connection:
    """Open a configured connection. The caller owns the connection.

    ``check_same_thread=False`` is required because FastAPI may run a sync
    endpoint and its dependency cleanup on different threadpool workers. Each
    connection is used by one request at a time, so it is never shared
    concurrently; the scanner opens its own connection in its worker thread.
    """
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(database_path), timeout=5.0, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    for pragma in _PRAGMAS:
        connection.execute(pragma)
    return connection


def apply_migrations(connection: sqlite3.Connection, migrations_dir: Path) -> list[int]:
    """Apply pending ``NNNN_name.sql`` files in order.

    Returns the versions applied during this call. Each migration runs inside a
    transaction together with its bookkeeping row.
    """
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    INTEGER PRIMARY KEY,
            name       TEXT    NOT NULL,
            applied_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        )
        """
    )
    connection.commit()

    already_applied = {
        row["version"] for row in connection.execute("SELECT version FROM schema_migrations")
    }

    applied_now: list[int] = []
    for migration_path in sorted(migrations_dir.glob("*.sql")):
        try:
            version = int(migration_path.name.split("_", 1)[0])
        except ValueError as exc:  # pragma: no cover - developer error
            raise ValueError(f"Migration file must start with a number: {migration_path.name}") from exc

        if version in already_applied:
            continue

        sql = migration_path.read_text(encoding="utf-8")
        connection.executescript(f"BEGIN;\n{sql}\nCOMMIT;")
        connection.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
            (version, migration_path.stem),
        )
        connection.commit()

        applied_now.append(version)
        logger.info(
            "migration_applied",
            extra={"event": "migration_applied", "version": version, "migration": migration_path.stem},
        )

    return applied_now
