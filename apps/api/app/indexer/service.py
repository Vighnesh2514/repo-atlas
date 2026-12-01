"""Background scan orchestration.

One worker thread per repository, tracked in ``index_runs``. The API returns a
run id immediately and the UI polls progress; SQLite writes are batched and
serialised by a single writer per scan.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from app.core.config import Settings
from app.core.errors import AppError
from app.db.connection import connect
from app.indexer.intelligence import run_intelligence
from app.indexer.scanner import (
    ScanLimits,
    ScanStats,
    ScannedDirectory,
    ScannedFile,
    iter_scan,
)

logger = logging.getLogger(__name__)

_PROGRESS_INTERVAL_FILES = 250
_PROGRESS_INTERVAL_SECONDS = 0.75

_lock = threading.Lock()
_active_repositories: set[int] = set()


class ScanInProgress(AppError):
    def __init__(self) -> None:
        super().__init__(
            "A scan is already running for this repository.",
            code="scan_in_progress",
            status_code=409,
        )


def is_scanning(repo_id: int) -> bool:
    with _lock:
        return repo_id in _active_repositories


def start_scan(repo_id: int, settings: Settings) -> int:
    """Create a run row and start the worker. Returns the run id."""
    with closing(connect(settings.database_path)) as connection:
        repo = connection.execute("SELECT id FROM repos WHERE id = ?", (repo_id,)).fetchone()
        if repo is None:
            raise AppError("Repository not found.", code="repository_not_found", status_code=404)

        with _lock:
            if repo_id in _active_repositories:
                raise ScanInProgress()
            _active_repositories.add(repo_id)

        try:
            cursor = connection.execute(
                "INSERT INTO index_runs (repo_id, status, trigger) VALUES (?, 'queued', 'manual')",
                (repo_id,),
            )
            connection.commit()
            run_id = int(cursor.lastrowid)
        except Exception:
            with _lock:
                _active_repositories.discard(repo_id)
            raise

    worker = threading.Thread(
        target=_worker,
        args=(repo_id, run_id, settings),
        name=f"repo-atlas-scan-{repo_id}",
        daemon=True,
    )
    try:
        worker.start()
    except Exception:
        with _lock:
            _active_repositories.discard(repo_id)
        raise
    return run_id


def _worker(repo_id: int, run_id: int, settings: Settings) -> None:
    try:
        _run_scan(repo_id, run_id, settings)
    except Exception as exc:  # pragma: no cover - exercised through failure paths
        logger.error(
            "scan_failed",
            extra={
                "event": "scan_failed",
                "repo_id": repo_id,
                "run_id": run_id,
                "error_type": type(exc).__name__,
            },
        )
    finally:
        with _lock:
            _active_repositories.discard(repo_id)


def _run_scan(repo_id: int, run_id: int, settings: Settings) -> None:
    with closing(connect(settings.database_path)) as connection:
        repo = connection.execute(
            "SELECT id, root_path, index_generation FROM repos WHERE id = ?", (repo_id,)
        ).fetchone()
        if repo is None:
            return

        root = Path(repo["root_path"])
        started = time.monotonic()

        connection.execute(
            "UPDATE index_runs SET status = 'running', started_at = "
            "(strftime('%Y-%m-%dT%H:%M:%fZ','now')) WHERE id = ?",
            (run_id,),
        )
        connection.execute("UPDATE repos SET status = 'indexing' WHERE id = ?", (repo_id,))
        # A full rescan replaces the previous snapshot. Phase 3 will make this
        # incremental; Phase 2 favours a predictable, simple rebuild.
        connection.execute("DELETE FROM files WHERE repo_id = ?", (repo_id,))
        connection.execute("DELETE FROM directories WHERE repo_id = ?", (repo_id,))
        connection.commit()

        limits = ScanLimits(
            max_files=settings.max_files,
            max_depth=settings.max_depth,
            max_file_bytes=settings.max_file_bytes,
            extra_excluded_dirs=settings.exclude_dirs,
        )
        stats = ScanStats()

        directory_buffer: list[tuple[object, ...]] = []
        last_progress = started
        last_progress_files = 0

        try:
            for event, payload in iter_scan(root, limits, stats):
                if event == "directory":
                    directory = payload
                    assert isinstance(directory, ScannedDirectory)
                    directory_buffer.append(
                        (
                            repo_id,
                            directory.rel_path,
                            directory.parent_path,
                            directory.name,
                            directory.depth,
                        )
                    )
                    if len(directory_buffer) >= 200:
                        _insert_directories(connection, directory_buffer)
                        directory_buffer = []
                elif event == "files":
                    files = payload
                    assert isinstance(files, list)
                    _insert_files(connection, repo_id, run_id, files)

                now = time.monotonic()
                if (
                    stats.files_indexed - last_progress_files >= _PROGRESS_INTERVAL_FILES
                    or now - last_progress >= _PROGRESS_INTERVAL_SECONDS
                ):
                    connection.commit()
                    _write_progress(connection, run_id, stats)
                    connection.commit()
                    last_progress = now
                    last_progress_files = stats.files_indexed

            if directory_buffer:
                _insert_directories(connection, directory_buffer)

            connection.commit()
            _refresh_directory_counts(connection, repo_id)
            intelligence = run_intelligence(connection, repo_id, root, run_id, settings)
            _finalise(connection, repo_id, run_id, repo["index_generation"], stats)
            connection.commit()

            logger.info(
                "scan_completed",
                extra={
                    "event": "scan_completed",
                    "repo_id": repo_id,
                    "run_id": run_id,
                    "files": stats.files_indexed,
                    "directories": stats.directories_seen,
                    "skipped_files": stats.skipped_files,
                    "truncated": stats.truncated,
                    "files_parsed": intelligence.files_parsed,
                    "files_parse_failed": intelligence.files_failed,
                    "symbols": intelligence.symbols,
                    "imports": intelligence.imports,
                    "chunks": intelligence.chunks,
                },
            )
        except Exception as exc:
            connection.rollback()
            _cleanup_failed_scan(connection, repo_id, run_id, exc)
            raise


def reconcile_interrupted_scans(connection: sqlite3.Connection) -> int:
    """Mark runs left behind by a previous process as failed.

    The scan worker is an in-process thread, so a restart cannot resume it.
    Without this, the UI would poll a run that will never finish.
    """
    cursor = connection.execute(
        """
        UPDATE index_runs
        SET status = 'failed',
            finished_at = (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            error_message = COALESCE(error_message, 'Interrupted by a server restart.')
        WHERE status IN ('queued', 'running')
        """
    )
    connection.execute("UPDATE repos SET status = 'error' WHERE status = 'indexing'")
    connection.commit()
    return int(cursor.rowcount)


def _insert_files(
    connection: sqlite3.Connection,
    repo_id: int,
    run_id: int,
    files: Iterable[ScannedFile],
) -> None:
    connection.executemany(
        """
        INSERT INTO files (
            repo_id, rel_path, dir_path, name, ext, language, size_bytes, mtime_ns,
            line_count, parse_status, is_binary, is_generated, indexed_at,
            index_run_id, skip_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 0, 0,
                  strftime('%Y-%m-%dT%H:%M:%fZ','now'), ?, ?)
        """,
        [
            (
                repo_id,
                file.rel_path,
                file.dir_path,
                file.name,
                file.ext,
                file.language,
                file.size_bytes,
                file.mtime_ns,
                file.parse_status,
                run_id,
                file.skip_reason,
            )
            for file in files
        ],
    )


def _insert_directories(
    connection: sqlite3.Connection, rows: list[tuple[object, ...]]
) -> None:
    connection.executemany(
        """
        INSERT INTO directories (repo_id, rel_path, parent_path, name, depth)
        VALUES (?, ?, ?, ?, ?)
        """,
        rows,
    )


def _write_progress(connection: sqlite3.Connection, run_id: int, stats: ScanStats) -> None:
    connection.execute(
        """
        UPDATE index_runs
        SET files_seen = ?, files_indexed = ?, directories_seen = ?,
            skipped_directories = ?, skipped_files = ?, truncated = ?
        WHERE id = ?
        """,
        (
            stats.files_seen,
            stats.files_indexed,
            stats.directories_seen,
            stats.skipped_directories,
            stats.skipped_files,
            1 if stats.truncated else 0,
            run_id,
        ),
    )


def _refresh_directory_counts(connection: sqlite3.Connection, repo_id: int) -> None:
    connection.execute(
        """
        UPDATE directories
        SET file_count = (
            SELECT COUNT(*) FROM files f
            WHERE f.repo_id = directories.repo_id AND f.dir_path = directories.rel_path
        )
        WHERE repo_id = ?
        """,
        (repo_id,),
    )
    connection.execute(
        """
        UPDATE directories
        SET child_dir_count = (
            SELECT COUNT(*) FROM directories d
            WHERE d.repo_id = directories.repo_id
              AND d.parent_path = directories.rel_path
              AND d.rel_path <> ''
        )
        WHERE repo_id = ?
        """,
        (repo_id,),
    )


def _finalise(
    connection: sqlite3.Connection,
    repo_id: int,
    run_id: int,
    index_generation: int,
    stats: ScanStats,
) -> None:
    summary = connection.execute(
        """
        SELECT COUNT(*) AS files,
               COALESCE(SUM(size_bytes), 0) AS bytes,
               COALESCE(SUM(CASE WHEN language IS NOT NULL THEN 1 ELSE 0 END), 0) AS supported
        FROM files WHERE repo_id = ?
        """,
        (repo_id,),
    ).fetchone()
    directory_count = connection.execute(
        "SELECT COUNT(*) AS count FROM directories WHERE repo_id = ? AND rel_path <> ''",
        (repo_id,),
    ).fetchone()
    intelligence = connection.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM symbols WHERE repo_id = ?) AS symbols,
            (SELECT COUNT(*) FROM edges
             WHERE repo_id = ? AND kind IN ('imports', 're_exports')) AS imports,
            (SELECT COUNT(DISTINCT dst_file_id) FROM edges
             WHERE repo_id = ? AND status = 'resolved' AND dst_file_id IS NOT NULL) AS dependencies
        """,
        (repo_id, repo_id, repo_id),
    ).fetchone()

    _write_progress(connection, run_id, stats)
    connection.execute(
        """
        UPDATE index_runs
        SET status = 'completed', finished_at = (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            files_indexed = ?, truncated = ?
        WHERE id = ?
        """,
        (
            int(summary["files"]),
            1 if stats.truncated else 0,
            run_id,
        ),
    )
    connection.execute(
        """
        UPDATE repos
        SET status = 'ready',
            file_count = ?,
            directory_count = ?,
            supported_file_count = ?,
            total_size_bytes = ?,
            symbol_count = ?,
            import_count = ?,
            dependency_count = ?,
            last_indexed_at = (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            index_generation = ?
        WHERE id = ?
        """,
        (
            int(summary["files"]),
            int(directory_count["count"]),
            int(summary["supported"]),
            int(summary["bytes"]),
            int(intelligence["symbols"]),
            int(intelligence["imports"]),
            int(intelligence["dependencies"]),
            int(index_generation) + 1,
            repo_id,
        ),
    )


def _cleanup_failed_scan(
    connection: sqlite3.Connection, repo_id: int, run_id: int, exc: Exception
) -> None:
    try:
        connection.execute("DELETE FROM files WHERE repo_id = ?", (repo_id,))
        connection.execute("DELETE FROM directories WHERE repo_id = ?", (repo_id,))
        connection.execute(
            """
            UPDATE repos
            SET status = 'error', file_count = 0, directory_count = 0,
                supported_file_count = 0, total_size_bytes = 0
            WHERE id = ?
            """,
            (repo_id,),
        )
        connection.execute(
            """
            UPDATE index_runs
            SET status = 'failed', finished_at = (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                error_message = ?
            WHERE id = ?
            """,
            (str(exc)[:500], run_id),
        )
        connection.commit()
    except Exception as exc:  # pragma: no cover - best-effort cleanup
        logger.error(
            "scan_cleanup_failed",
            extra={
                "event": "scan_cleanup_failed",
                "repo_id": repo_id,
                "run_id": run_id,
                "error_type": type(exc).__name__,
            },
        )


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
