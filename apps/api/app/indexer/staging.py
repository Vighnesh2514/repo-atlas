"""Scratch SQLite databases that hold a scan's new index data until publication.

Each scan builds its rows in a private database file that uses the same schema
as the main database. Readers never open these files. The file is removed when
the scan ends, whether it succeeded or failed. Anything left behind by a
process that stopped mid-scan is removed by ``sweep_staging`` at startup.

Stage 1 provides the lifecycle only; the scanner does not use it yet.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.core.config import Settings
from app.db.connection import apply_migrations

logger = logging.getLogger(__name__)

_SIDECAR_SUFFIXES = ("", "-journal", "-wal", "-shm")
_STAGING_PATTERN = "repo-*-run-*.staging.db*"

# Placeholder for an edge whose source file is published and not staged.
UNSTAGED_SOURCE_ID = -1


def staging_path(settings: Settings, repo_id: int, run_id: int) -> Path:
    return settings.staging_dir / f"repo-{repo_id}-run-{run_id}.staging.db"


@contextmanager
def staging_database(settings: Settings, repo_id: int, run_id: int) -> Iterator[sqlite3.Connection]:
    """Yield a fresh staging database with the current schema, then remove it.

    The file is removed even when the body raises. A removal failure is logged
    and left for the startup sweep; it never replaces the body's exception.
    """
    path = staging_path(settings, repo_id, run_id)
    _remove_files(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(str(path), timeout=5.0)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA journal_mode = OFF")
        connection.execute("PRAGMA synchronous = OFF")
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("PRAGMA temp_store = MEMORY")
        apply_migrations(connection, settings.migrations_dir)
        yield connection
    finally:
        connection.close()
        _remove_files(path)


def ensure_path_reference_table(connection: sqlite3.Connection) -> None:
    """Create the staging-only table that records import endpoints by path.

    Staged edges cannot point at main-database file ids, so each one stores its
    source and target repository-relative paths here. It exists only in staging
    databases and is created on first use, so a plain staging database still
    matches the main schema exactly.
    """
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS staged_edge_reference (
            edge_id     INTEGER PRIMARY KEY REFERENCES edges(id) ON DELETE CASCADE,
            src_path    TEXT    NOT NULL,
            target_path TEXT
        )
        """
    )


def stage_import_edges(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    rel_path: str,
    language: str,
    imports: list,
    resolver,
    known_paths: list[str],
    targets=None,
) -> None:
    """Stage the import edges of a file that is *not* itself being staged.

    Used when the file set changes and unchanged importers must be re-resolved.
    The source file keeps its published row, so no staging ``files`` row exists
    for it and ``edges.src_file_id`` is written as ``UNSTAGED_SOURCE_ID``. That
    value is a placeholder: publication resolves every endpoint from
    ``staged_edge_reference`` by path and never reads ``edges.src_file_id``.
    """
    from app.indexer.intelligence import PathImportTargets, insert_import_edges

    if targets is None:
        targets = PathImportTargets(known_paths)
    insert_import_edges(
        connection,
        repo_id=repo_id,
        file_id=UNSTAGED_SOURCE_ID,
        rel_path=rel_path,
        language=language,
        imports=imports,
        resolver=resolver,
        targets=targets,
    )


def sweep_staging(settings: Settings) -> int:
    """Remove staging files left by earlier processes. Returns the number removed.

    Call only at startup, before any scan can run in this process.
    """
    directory = settings.staging_dir
    if not directory.is_dir():
        return 0

    removed = 0
    for candidate in sorted(directory.glob(_STAGING_PATTERN)):
        if _remove_one(candidate):
            removed += 1
    return removed


def _remove_files(path: Path) -> None:
    for suffix in _SIDECAR_SUFFIXES:
        _remove_one(Path(f"{path}{suffix}"))


def _remove_one(path: Path) -> bool:
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.error(
            "staging_cleanup_failed",
            extra={
                "event": "staging_cleanup_failed",
                "file": path.name,
                "error_type": type(exc).__name__,
            },
        )
        return False
    return True
