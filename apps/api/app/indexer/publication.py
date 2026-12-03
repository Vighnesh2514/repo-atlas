"""Atomic publication of a staged scan into the main index.

The scanner builds new and modified files in a separate staging database. This
module copies them into the main database in one ``BEGIN IMMEDIATE``
transaction, so readers move from the old snapshot to the new one in a single
step and never observe a partial index.

The transaction also:

* checks the repository still exists and is still at the generation the scan
  was planned against, so a stale or out-of-order scan cannot publish;
* marks the run completed and bumps ``index_generation``, which invalidates the
  graph cache and stale-evidence checks;
* recomputes repository aggregates from the published rows.

Cross-database references are resolved by repository-relative path, never by
staging ids. File ids of modified files are preserved; only new files receive
new ids. If anything fails the transaction rolls back, so the previously
published snapshot is untouched.

The connection passed to :func:`publish` or :func:`mark_scan_failed` must not
have an open transaction.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import AppError
from app.core.paths import canonical_relative_path

logger = logging.getLogger(__name__)

_BUSY_RETRY_SECONDS = 0.05
_DEFAULT_ATTEMPTS = 2


class PublicationError(Exception):
    """Publication could not complete; the published snapshot is unchanged."""


class RepositoryMissing(PublicationError):
    def __init__(self, repo_id: int) -> None:
        super().__init__(f"Repository {repo_id} no longer exists.")
        self.repo_id = repo_id


class GenerationConflict(PublicationError):
    def __init__(self, repo_id: int, expected: int, actual: int) -> None:
        super().__init__(
            f"Repository {repo_id} moved from generation {expected} to {actual} "
            "while this scan was running; refusing to publish a stale snapshot."
        )
        self.repo_id = repo_id
        self.expected = expected
        self.actual = actual


@dataclass(frozen=True, slots=True)
class RunStatistics:
    """Intelligence counters for the run, published with the snapshot."""

    files_parsed: int = 0
    files_parse_failed: int = 0
    symbols_extracted: int = 0
    imports_extracted: int = 0
    dependencies_resolved: int = 0


@dataclass(frozen=True, slots=True)
class PublicationResult:
    generation: int
    files_new: int
    files_modified: int
    files_deleted: int
    files_total: int
    symbols: int
    edges: int
    chunks: int


def publish(
    connection: sqlite3.Connection,
    staging_path: Path,
    *,
    repo_id: int,
    run_id: int,
    baseline_generation: int,
    deleted_paths: Iterable[str] = (),
    truncated: bool = False,
    statistics: RunStatistics | None = None,
    max_attempts: int = _DEFAULT_ATTEMPTS,
) -> PublicationResult:
    """Publish a staging database into the main database atomically.

    ``baseline_generation`` is the ``repos.index_generation`` the scan planned
    against. ``deleted_paths`` are the files removed from disk. A busy or locked
    database is retried once; generation conflicts and missing repositories are
    never retried.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1.")

    tombstones = tuple(dict.fromkeys(_safe_path(path) for path in deleted_paths))
    connection.execute("ATTACH DATABASE ? AS staged", (str(staging_path),))
    try:
        for attempt in range(1, max_attempts + 1):
            try:
                return _publish_once(
                    connection,
                    repo_id=repo_id,
                    run_id=run_id,
                    baseline_generation=baseline_generation,
                    tombstones=tombstones,
                    truncated=truncated,
                    statistics=statistics,
                )
            except sqlite3.OperationalError as exc:
                if attempt >= max_attempts or not _is_busy(exc):
                    raise
                logger.warning(
                    "publication_busy_retry",
                    extra={
                        "event": "publication_busy_retry",
                        "repo_id": repo_id,
                        "run_id": run_id,
                        "attempt": attempt,
                    },
                )
                time.sleep(_BUSY_RETRY_SECONDS)
        raise AssertionError("unreachable")  # pragma: no cover
    finally:
        _drop_temp_tables(connection)
        connection.execute("DETACH DATABASE staged")


def mark_scan_failed(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    run_id: int,
    message: str,
    baseline_generation: int,
) -> bool:
    """Record a failed scan without disturbing the published snapshot.

    The repository keeps ``status='ready'`` when a snapshot was already
    published, and becomes ``error`` when the initial scan failed. Returns True
    if the repository state was updated.

    A failure whose run row is no longer queued/running, or whose generation has
    moved on since it started, was superseded: its own run row is still marked
    failed, but the repository state is left to the newer scan.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute(
            "SELECT index_generation, file_count, last_indexed_at FROM repos WHERE id = ?",
            (repo_id,),
        ).fetchone()
        if row is None:
            connection.rollback()
            return False

        updated_run = connection.execute(
            """
            UPDATE index_runs
            SET status = 'failed',
                finished_at = (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                error_message = ?
            WHERE id = ? AND repo_id = ? AND status IN ('queued', 'running')
            """,
            (message[:500], run_id, repo_id),
        ).rowcount

        if int(row["index_generation"]) != baseline_generation:
            connection.commit()
            return False

        has_snapshot = (
            int(row["index_generation"]) > 0
            or int(row["file_count"]) > 0
            or row["last_indexed_at"] is not None
        )
        connection.execute(
            "UPDATE repos SET status = ? WHERE id = ? AND index_generation = ?",
            ("ready" if has_snapshot else "error", repo_id, baseline_generation),
        )
        connection.commit()
        return updated_run == 1
    except Exception:
        connection.rollback()
        raise


def mark_scan_cancelled(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    run_id: int,
    baseline_generation: int,
) -> bool:
    """Record a cancelled scan without disturbing the published snapshot.

    Mirrors :func:`mark_scan_failed` guards: the run row only changes while it
    is still queued/running, and the repository status only changes when the
    generation still matches the baseline. Returns True if the run row was
    updated.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute(
            "SELECT index_generation, file_count, last_indexed_at FROM repos WHERE id = ?",
            (repo_id,),
        ).fetchone()
        if row is None:
            connection.rollback()
            return False

        updated_run = connection.execute(
            """
            UPDATE index_runs
            SET status = 'cancelled',
                finished_at = (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                error_message = NULL
            WHERE id = ? AND repo_id = ? AND status IN ('queued', 'running')
            """,
            (run_id, repo_id),
        ).rowcount

        if int(row["index_generation"]) != baseline_generation:
            connection.commit()
            return updated_run == 1

        has_snapshot = (
            int(row["index_generation"]) > 0
            or int(row["file_count"]) > 0
            or row["last_indexed_at"] is not None
        )
        connection.execute(
            "UPDATE repos SET status = ? WHERE id = ? AND index_generation = ?",
            ("ready" if has_snapshot else "error", repo_id, baseline_generation),
        )
        connection.commit()
        return updated_run == 1
    except Exception:
        connection.rollback()
        raise


def _publish_once(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    run_id: int,
    baseline_generation: int,
    tombstones: Sequence[str],
    truncated: bool,
    statistics: RunStatistics | None,
) -> PublicationResult:
    connection.execute("BEGIN IMMEDIATE")
    try:
        repo = connection.execute(
            "SELECT index_generation FROM repos WHERE id = ?", (repo_id,)
        ).fetchone()
        if repo is None:
            raise RepositoryMissing(repo_id)
        actual_generation = int(repo["index_generation"])
        if actual_generation != baseline_generation:
            raise GenerationConflict(repo_id, baseline_generation, actual_generation)

        _validate_staged_inputs(connection, repo_id, tombstones)
        counts = _apply(
            connection,
            repo_id,
            run_id,
            baseline_generation,
            tombstones,
            truncated,
            statistics,
        )
        connection.commit()
        return counts
    except Exception:
        connection.rollback()
        raise


def _validate_staged_inputs(
    connection: sqlite3.Connection, repo_id: int, tombstones: Sequence[str]
) -> None:
    connection.execute("DROP TABLE IF EXISTS temp.staged_paths")
    connection.execute("CREATE TEMP TABLE staged_paths (path TEXT PRIMARY KEY)")
    try:
        connection.execute(
            "INSERT INTO staged_paths (path) SELECT rel_path FROM staged.files WHERE repo_id = ?",
            (repo_id,),
        )
    except sqlite3.IntegrityError as exc:
        raise PublicationError("The staging database contains duplicate file paths.") from exc

    for row in connection.execute("SELECT path FROM staged_paths"):
        if row["path"] != _safe_path(row["path"]):
            raise PublicationError(f"Staged path is not canonical: {row['path']!r}")

    if tombstones:
        placeholders = ",".join("?" for _ in tombstones)
        clash = connection.execute(
            f"SELECT path FROM staged_paths WHERE path IN ({placeholders}) LIMIT 1",
            tombstones,
        ).fetchone()
        if clash is not None:
            raise PublicationError(f"Staged file {clash['path']!r} is also marked deleted.")

    if not _has_table(connection, "staged_edge_reference"):
        edges = connection.execute(
            "SELECT COUNT(*) FROM staged.edges WHERE repo_id = ?", (repo_id,)
        ).fetchone()[0]
        if int(edges) > 0:
            raise PublicationError(
                "Staged edges were written without path references and cannot be published."
            )
        return

    calls = connection.execute(
        "SELECT COUNT(*) FROM staged.edges WHERE repo_id = ? AND kind = 'calls'",
        (repo_id,),
    ).fetchone()[0]
    if int(calls) > 0:
        if not _has_table(connection, "staged_call_reference"):
            raise PublicationError("Staged call edges are missing symbol references.")
        missing = connection.execute(
            """
            SELECT COUNT(*) FROM staged.edges e
            LEFT JOIN staged.staged_call_reference r ON r.edge_id = e.id
            WHERE e.repo_id = ? AND e.kind = 'calls' AND r.edge_id IS NULL
            """,
            (repo_id,),
        ).fetchone()[0]
        if int(missing) > 0:
            raise PublicationError("Staged call edges are missing symbol references.")

    rows = connection.execute(
        """
        SELECT e.id, r.src_path, r.target_path
        FROM staged.edges e
        LEFT JOIN staged.staged_edge_reference r ON r.edge_id = e.id
        WHERE e.repo_id = ?
        """,
        (repo_id,),
    ).fetchall()
    published = {
        row["rel_path"]
        for row in connection.execute("SELECT rel_path FROM files WHERE repo_id = ?", (repo_id,))
    }
    staged = {row["path"] for row in connection.execute("SELECT path FROM staged_paths")}
    known = published | staged
    deleted = set(tombstones)
    for row in rows:
        if row["src_path"] is None:
            raise PublicationError(f"Staged edge {row['id']} has no path reference.")
        if row["src_path"] not in known or row["src_path"] in deleted:
            raise PublicationError(
                f"Staged edge {row['id']} has an unknown source {row['src_path']!r}."
            )
        target = row["target_path"]
        if target is not None and (target not in known or target in deleted):
            raise PublicationError(
                f"Staged edge {row['id']} has an unknown target {target!r}."
            )


def _apply(
    connection: sqlite3.Connection,
    repo_id: int,
    run_id: int,
    baseline_generation: int,
    tombstones: Sequence[str],
    truncated: bool,
    statistics: RunStatistics | None,
) -> PublicationResult:
    run_statistics = statistics or RunStatistics()
    files_new, files_modified = _categorise(connection, repo_id)

    deleted = _delete_tombstones(connection, repo_id, tombstones)
    _update_modified(connection, repo_id, run_id)
    _delete_modified_dependents(connection, repo_id)
    _insert_new(connection, repo_id, run_id)
    _map_files(connection, repo_id)

    _insert_chunks(connection, repo_id)
    _insert_symbols(connection, repo_id)
    _map_symbols(connection, repo_id)
    _link_symbol_parents(connection)
    _delete_reresolved_edges(connection, repo_id)
    _delete_staged_call_edges(connection, repo_id)
    _insert_edges(connection, repo_id)
    _insert_call_edges(connection, repo_id)
    _replace_directories(connection, repo_id)

    aggregate = _recompute_aggregates(connection, repo_id)
    connection.execute(
        """
        UPDATE index_runs
        SET status = 'completed',
            finished_at = (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            files_indexed = ?,
            truncated = ?,
            files_parsed = ?,
            files_parse_failed = ?,
            symbols_extracted = ?,
            imports_extracted = ?,
            dependencies_resolved = ?
        WHERE id = ? AND repo_id = ? AND status IN ('queued', 'running')
        """,
        (
            aggregate["files"],
            1 if truncated else 0,
            run_statistics.files_parsed,
            run_statistics.files_parse_failed,
            run_statistics.symbols_extracted,
            run_statistics.imports_extracted,
            run_statistics.dependencies_resolved,
            run_id,
            repo_id,
        ),
    )
    changed = connection.execute(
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
        WHERE id = ? AND index_generation = ?
        """,
        (
            aggregate["files"],
            aggregate["directories"],
            aggregate["supported"],
            aggregate["bytes"],
            aggregate["symbols"],
            aggregate["imports"],
            aggregate["dependencies"],
            baseline_generation + 1,
            repo_id,
            baseline_generation,
        ),
    ).rowcount
    if changed != 1:  # pragma: no cover - the BEGIN IMMEDIATE check already holds the lock
        raise GenerationConflict(repo_id, baseline_generation, baseline_generation + 1)

    return PublicationResult(
        generation=baseline_generation + 1,
        files_new=files_new,
        files_modified=files_modified,
        files_deleted=deleted,
        files_total=aggregate["files"],
        symbols=aggregate["symbols"],
        edges=aggregate["imports"],
        chunks=_count(connection, "code_chunks", repo_id),
    )


def _categorise(connection: sqlite3.Connection, repo_id: int) -> tuple[int, int]:
    row = connection.execute(
        """
        SELECT
            SUM(CASE WHEN f.id IS NULL THEN 1 ELSE 0 END) AS new_files,
            SUM(CASE WHEN f.id IS NOT NULL THEN 1 ELSE 0 END) AS modified_files
        FROM staged.files s
        LEFT JOIN files f ON f.repo_id = s.repo_id AND f.rel_path = s.rel_path
        WHERE s.repo_id = ?
        """,
        (repo_id,),
    ).fetchone()
    return int(row["new_files"] or 0), int(row["modified_files"] or 0)


def _delete_tombstones(
    connection: sqlite3.Connection, repo_id: int, tombstones: Sequence[str]
) -> int:
    if not tombstones:
        return 0
    placeholders = ",".join("?" for _ in tombstones)
    return connection.execute(
        f"DELETE FROM files WHERE repo_id = ? AND rel_path IN ({placeholders})",
        (repo_id, *tombstones),
    ).rowcount


def _update_modified(connection: sqlite3.Connection, repo_id: int, run_id: int) -> None:
    connection.execute(
        """
        UPDATE files AS f
        SET dir_path = s.dir_path,
            name = s.name,
            ext = s.ext,
            language = s.language,
            size_bytes = s.size_bytes,
            mtime_ns = s.mtime_ns,
            content_hash = s.content_hash,
            line_count = s.line_count,
            parse_status = s.parse_status,
            parse_error = s.parse_error,
            is_binary = s.is_binary,
            is_generated = s.is_generated,
            indexed_at = strftime('%Y-%m-%dT%H:%M:%fZ','now'),
            index_run_id = ?,
            skip_reason = s.skip_reason,
            symbol_count = s.symbol_count,
            import_count = s.import_count,
            parse_duration_ms = s.parse_duration_ms
        FROM staged.files AS s
        WHERE s.repo_id = f.repo_id AND s.rel_path = f.rel_path AND f.repo_id = ?
        """,
        (run_id, repo_id),
    )


def _delete_modified_dependents(connection: sqlite3.Connection, repo_id: int) -> None:
    staged_ids = (
        "SELECT f.id FROM files f JOIN staged.files s "
        "ON s.repo_id = f.repo_id AND s.rel_path = f.rel_path WHERE f.repo_id = ?"
    )
    connection.execute(f"DELETE FROM code_chunks WHERE file_id IN ({staged_ids})", (repo_id,))
    connection.execute(f"DELETE FROM symbols WHERE file_id IN ({staged_ids})", (repo_id,))
    connection.execute(f"DELETE FROM edges WHERE src_file_id IN ({staged_ids})", (repo_id,))


def _insert_new(connection: sqlite3.Connection, repo_id: int, run_id: int) -> None:
    connection.execute(
        """
        INSERT INTO files (
            repo_id, rel_path, dir_path, name, ext, language, size_bytes, mtime_ns,
            content_hash, line_count, parse_status, parse_error, is_binary, is_generated,
            indexed_at, index_run_id, skip_reason, symbol_count, import_count, parse_duration_ms
        )
        SELECT
            s.repo_id, s.rel_path, s.dir_path, s.name, s.ext, s.language, s.size_bytes,
            s.mtime_ns, s.content_hash, s.line_count, s.parse_status, s.parse_error,
            s.is_binary, s.is_generated, strftime('%Y-%m-%dT%H:%M:%fZ','now'), ?,
            s.skip_reason, s.symbol_count, s.import_count, s.parse_duration_ms
        FROM staged.files s
        WHERE s.repo_id = ?
          AND NOT EXISTS (
              SELECT 1 FROM files f WHERE f.repo_id = s.repo_id AND f.rel_path = s.rel_path
          )
        """,
        (run_id, repo_id),
    )


def _map_files(connection: sqlite3.Connection, repo_id: int) -> None:
    connection.execute("DROP TABLE IF EXISTS temp.stage_file_map")
    connection.execute(
        "CREATE TEMP TABLE stage_file_map ("
        "staging_file_id INTEGER PRIMARY KEY, main_file_id INTEGER NOT NULL)"
    )
    connection.execute(
        """
        INSERT INTO stage_file_map (staging_file_id, main_file_id)
        SELECT s.id, f.id
        FROM staged.files s
        JOIN files f ON f.repo_id = s.repo_id AND f.rel_path = s.rel_path
        WHERE s.repo_id = ?
        """,
        (repo_id,),
    )


def _insert_chunks(connection: sqlite3.Connection, repo_id: int) -> None:
    connection.execute(
        """
        INSERT INTO code_chunks (
            repo_id, file_id, symbol_id, start_line, end_line, text, token_estimate, chunk_hash
        )
        SELECT ?, m.main_file_id, NULL, c.start_line, c.end_line, c.text,
               c.token_estimate, c.chunk_hash
        FROM staged.code_chunks c
        JOIN stage_file_map m ON m.staging_file_id = c.file_id
        WHERE c.repo_id = ?
        """,
        (repo_id, repo_id),
    )


def _insert_symbols(connection: sqlite3.Connection, repo_id: int) -> None:
    connection.execute(
        """
        INSERT INTO symbols (
            repo_id, file_id, parent_symbol_id, name, qualname, kind,
            start_line, start_col, end_line, end_col, signature, is_exported,
            doc, visibility, parameters_json, language
        )
        SELECT ?, m.main_file_id, NULL, s.name, s.qualname, s.kind,
               s.start_line, s.start_col, s.end_line, s.end_col, s.signature,
               s.is_exported, s.doc, s.visibility, s.parameters_json, s.language
        FROM staged.symbols s
        JOIN stage_file_map m ON m.staging_file_id = s.file_id
        WHERE s.repo_id = ?
        """,
        (repo_id, repo_id),
    )


def _map_symbols(connection: sqlite3.Connection, repo_id: int) -> None:
    connection.execute("DROP TABLE IF EXISTS temp.stage_symbol_map")
    connection.execute(
        "CREATE TEMP TABLE stage_symbol_map ("
        "staging_symbol_id INTEGER PRIMARY KEY, main_symbol_id INTEGER NOT NULL)"
    )
    connection.execute(
        """
        INSERT INTO stage_symbol_map (staging_symbol_id, main_symbol_id)
        SELECT s.id, ms.id
        FROM staged.symbols s
        JOIN stage_file_map m ON m.staging_file_id = s.file_id
        JOIN symbols ms
          ON ms.file_id = m.main_file_id
         AND ms.qualname = s.qualname
         AND ms.start_line = s.start_line
        WHERE s.repo_id = ?
        """,
        (repo_id,),
    )


def _link_symbol_parents(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        UPDATE symbols
        SET parent_symbol_id = (
            SELECT parent_map.main_symbol_id
            FROM staged.symbols ps
            JOIN stage_symbol_map self_map ON self_map.staging_symbol_id = ps.id
            JOIN stage_symbol_map parent_map
              ON parent_map.staging_symbol_id = ps.parent_symbol_id
            WHERE self_map.main_symbol_id = symbols.id
        )
        WHERE id IN (SELECT main_symbol_id FROM stage_symbol_map)
          AND EXISTS (
              SELECT 1 FROM staged.symbols ps
              JOIN stage_symbol_map self_map ON self_map.staging_symbol_id = ps.id
              WHERE self_map.main_symbol_id = symbols.id
                AND ps.parent_symbol_id IS NOT NULL
          )
        """
    )


def _delete_reresolved_edges(connection: sqlite3.Connection, repo_id: int) -> None:
    """Drop outgoing import edges of every file whose imports were staged again.

    This covers modified files and unchanged importers re-resolved because the
    file set changed. Without it an unchanged importer would end up with both
    its old edges and its new ones. Call edges are handled separately so a
    call-only refresh does not delete import declarations.
    """
    if not _has_table(connection, "staged_edge_reference"):
        return
    connection.execute(
        """
        DELETE FROM edges
        WHERE repo_id = ?
          AND kind IN ('imports', 're_exports')
          AND src_file_id IN (
              SELECT f.id FROM files f
              WHERE f.repo_id = ?
                AND f.rel_path IN (
                    SELECT DISTINCT r.src_path
                    FROM staged.edges e
                    JOIN staged.staged_edge_reference r ON r.edge_id = e.id
                    WHERE e.kind IN ('imports', 're_exports')
                )
          )
        """,
        (repo_id, repo_id),
    )


def _delete_staged_call_edges(connection: sqlite3.Connection, repo_id: int) -> None:
    """Drop call edges for every source file whose call sites were staged."""
    if not _has_table(connection, "staged_edge_reference"):
        return
    connection.execute(
        """
        DELETE FROM edges
        WHERE repo_id = ?
          AND kind = 'calls'
          AND src_file_id IN (
              SELECT f.id FROM files f
              WHERE f.repo_id = ?
                AND f.rel_path IN (
                    SELECT DISTINCT r.src_path
                    FROM staged.edges e
                    JOIN staged.staged_edge_reference r ON r.edge_id = e.id
                    WHERE e.kind = 'calls'
                )
          )
        """,
        (repo_id, repo_id),
    )


def _insert_edges(connection: sqlite3.Connection, repo_id: int) -> None:
    if not _has_table(connection, "staged_edge_reference"):
        return
    connection.execute(
        """
        INSERT INTO edges (
            repo_id, src_file_id, dst_file_id, kind, target_specifier, target_kind,
            confidence, resolution, reason, line, col, status, import_type,
            imported_name, alias, is_type_only
        )
        SELECT ?, src.id, dst.id, e.kind, e.target_specifier, e.target_kind,
               e.confidence, e.resolution, e.reason, e.line, e.col, e.status,
               e.import_type, e.imported_name, e.alias, e.is_type_only
        FROM staged.edges e
        JOIN staged.staged_edge_reference r ON r.edge_id = e.id
        JOIN files src ON src.repo_id = ? AND src.rel_path = r.src_path
        LEFT JOIN files dst ON dst.repo_id = ? AND dst.rel_path = r.target_path
        WHERE e.repo_id = ? AND e.kind <> 'calls'
        """,
        (repo_id, repo_id, repo_id, repo_id),
    )


def _insert_call_edges(connection: sqlite3.Connection, repo_id: int) -> None:
    """Publish call edges, mapping caller/callee symbols by path and span.

    The destination is degraded to unresolved when its symbol row is absent, so
    a stale staging reference can never become a dangling resolved edge.
    """
    if not _has_table(connection, "staged_call_reference") or not _has_table(
        connection, "staged_edge_reference"
    ):
        return
    connection.execute(
        """
        INSERT INTO edges (
            repo_id, src_file_id, src_symbol_id, dst_file_id, dst_symbol_id,
            kind, target_specifier, target_kind, confidence, resolution, reason,
            line, col, status, import_type, imported_name, alias, is_type_only
        )
        SELECT ?, src.id, ss.id,
               CASE WHEN ds.id IS NOT NULL THEN dst.id ELSE NULL END,
               ds.id, 'calls', e.target_specifier,
               CASE
                   WHEN e.status = 'resolved' AND ds.id IS NULL THEN 'unresolved'
                   ELSE e.target_kind
               END,
               e.confidence, e.resolution, e.reason, e.line, e.col,
               CASE
                   WHEN e.status = 'resolved' AND ds.id IS NULL THEN 'unresolved'
                   ELSE e.status
               END,
               e.import_type, e.imported_name, e.alias, e.is_type_only
        FROM staged.edges e
        JOIN staged.staged_edge_reference r ON r.edge_id = e.id
        JOIN staged.staged_call_reference cr ON cr.edge_id = e.id
        JOIN files src ON src.repo_id = ? AND src.rel_path = r.src_path
        LEFT JOIN symbols ss
          ON ss.file_id = src.id
         AND ss.qualname = cr.src_symbol_qualname
         AND ss.start_line = cr.src_symbol_start_line
        LEFT JOIN files dst ON dst.repo_id = ? AND dst.rel_path = r.target_path
        LEFT JOIN symbols ds
          ON ds.file_id = dst.id
         AND ds.qualname = cr.dst_symbol_qualname
         AND ds.start_line = cr.dst_symbol_start_line
        WHERE e.repo_id = ? AND e.kind = 'calls'
        """,
        (repo_id, repo_id, repo_id, repo_id),
    )


def _replace_directories(connection: sqlite3.Connection, repo_id: int) -> None:
    connection.execute("DELETE FROM directories WHERE repo_id = ?", (repo_id,))
    connection.execute(
        """
        INSERT INTO directories (repo_id, rel_path, parent_path, name, depth)
        SELECT ?, d.rel_path, d.parent_path, d.name, d.depth
        FROM staged.directories d
        WHERE d.repo_id = ?
        """,
        (repo_id, repo_id),
    )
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


def _recompute_aggregates(connection: sqlite3.Connection, repo_id: int) -> dict[str, int]:
    summary = connection.execute(
        """
        SELECT COUNT(*) AS files,
               COALESCE(SUM(size_bytes), 0) AS bytes,
               COALESCE(SUM(CASE WHEN language IS NOT NULL THEN 1 ELSE 0 END), 0) AS supported
        FROM files WHERE repo_id = ?
        """,
        (repo_id,),
    ).fetchone()
    directories = connection.execute(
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
             WHERE repo_id = ? AND kind IN ('imports', 're_exports')
               AND status = 'resolved' AND dst_file_id IS NOT NULL) AS dependencies
        """,
        (repo_id, repo_id, repo_id),
    ).fetchone()
    return {
        "files": int(summary["files"]),
        "bytes": int(summary["bytes"]),
        "supported": int(summary["supported"]),
        "directories": int(directories["count"]),
        "symbols": int(intelligence["symbols"]),
        "imports": int(intelligence["imports"]),
        "dependencies": int(intelligence["dependencies"]),
    }


def _has_table(connection: sqlite3.Connection, name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM staged.sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


def _drop_temp_tables(connection: sqlite3.Connection) -> None:
    for name in ("staged_paths", "stage_file_map", "stage_symbol_map"):
        connection.execute(f"DROP TABLE IF EXISTS temp.{name}")


def _count(connection: sqlite3.Connection, table: str, repo_id: int) -> int:
    return int(
        connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE repo_id = ?", (repo_id,)
        ).fetchone()[0]
    )


def _safe_path(path: str) -> str:
    """Canonical repository-relative path; rejects absolute and traversal paths."""
    try:
        return canonical_relative_path(path)
    except AppError as exc:
        raise PublicationError(f"Unsafe repository path {path!r}: {exc.message}") from exc


def _is_busy(exc: sqlite3.OperationalError) -> bool:
    message = str(exc).lower()
    return "locked" in message or "busy" in message
