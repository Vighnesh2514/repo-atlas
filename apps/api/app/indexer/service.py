"""Background scan orchestration.

One worker thread per repository, tracked in ``index_runs``. The API returns a
run id immediately and the UI polls progress.

A scan never mutates the published index in place. It discovers and hashes the
working tree, plans changes against the last published snapshot, builds the new
rows in a staging database, and publishes them in one transaction. A failure at
any point leaves the previous snapshot intact.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from app.analysis.resolver import ImportResolver
from app.core.config import Settings
from app.core.errors import AppError
from app.db.connection import connect
from app.indexer.change_detection import (
    ChangePlan,
    IndexedFile,
    ObservedFile,
    observe_file,
    plan_changes,
)
from app.indexer import calls as call_graph
from app.indexer import progress as scan_progress
from app.indexer.cancellation import (
    CancellationOutcome,
    ScanCancellation,
    ScanCancelled,
)
from app.indexer.intelligence import PathImportTargets, run_intelligence
from app.indexer.publication import (
    RunStatistics,
    mark_scan_cancelled,
    mark_scan_failed,
    publish,
)
from app.indexer.scanner import (
    ScanLimits,
    ScanStats,
    ScannedDirectory,
    ScannedFile,
    iter_scan,
)
from app.indexer.staging import stage_import_edges, staging_database, staging_path
from app.parsers.base import ParsedImport

logger = logging.getLogger(__name__)

# Files whose contents change how imports resolve. ``load_tsconfig`` reads only
# these names, from each importer's own directory.
CONFIG_FILE_NAMES = ("tsconfig.json", "jsconfig.json")
_CONFIG_KEY = "resolver_config:{repo_id}"

_lock = threading.Lock()
_active_repositories: set[int] = set()
_cancellations: dict[int, ScanCancellation] = {}

# Hashing is I/O-bound (open/read per file), so a small thread pool helps on
# large trees without saturating the machine. SHA-256 semantics are unchanged.
_HASH_WORKERS = min(8, max(1, os.cpu_count() or 1))
_HASH_MIN_BATCH = 32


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


def request_cancellation(repo_id: int, run_id: int) -> CancellationOutcome:
    """Ask the scan identified by ``run_id`` to stop at its next checkpoint.

    The run identity check and the token selection happen while holding the
    registry lock that ``start_scan`` also takes, so a scan replacement cannot
    slip between them. A request for a superseded run can never reach the token
    of a newer scan.

    Returns:

    * ``accepted`` — the matching scanning run will stop; its snapshot is kept.
    * ``too_late`` — publication has begun or the matching scan is finishing;
      the committed result stands.
    * ``stale_run`` — an active scan exists but is a different run.
    * ``no_active_scan`` — nothing is running for that repository.

    Safe to call repeatedly for the same run; it is accepted again but the
    event is only set once.
    """
    with _lock:
        token = _cancellations.get(repo_id)
        if token is None:
            return CancellationOutcome.NO_ACTIVE_SCAN
        if token.run_id != run_id:
            return CancellationOutcome.STALE_RUN
        outcome = token.request()
    if outcome is CancellationOutcome.ACCEPTED:
        scan_progress.mark_cancellation_requested(repo_id, run_id)
    return outcome


def start_scan(repo_id: int, settings: Settings, *, test_delay_ms: int = 0) -> int:
    """Create a run row and start the worker. Returns the run id.

    ``test_delay_ms`` is a browser-E2E hook only. It is honored exclusively when
    ``settings.environment == "test"`` and the caller (the API route) has
    already validated the request parameter; it never affects production scans.
    """
    with closing(connect(settings.database_path)) as connection:
        repo = connection.execute("SELECT id FROM repos WHERE id = ?", (repo_id,)).fetchone()
        if repo is None:
            raise AppError("Repository not found.", code="repository_not_found", status_code=404)

        # Reserve the repository first so a second scan cannot start, then
        # register the cancellation token once its run id exists. Until then a
        # cancellation request simply reports no active scan; clients cannot
        # know the run id before start_scan returns it.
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
            cancellation = ScanCancellation(run_id)
            with _lock:
                _cancellations[repo_id] = cancellation
        except Exception:
            with _lock:
                _active_repositories.discard(repo_id)
                _cancellations.pop(repo_id, None)
            raise

    worker = threading.Thread(
        target=_worker,
        args=(repo_id, run_id, settings, cancellation, test_delay_ms),
        name=f"repo-atlas-scan-{repo_id}",
        daemon=True,
    )
    try:
        worker.start()
    except Exception:
        _forget_scan(repo_id, cancellation)
        raise
    return run_id


def scan_progress_payload(
    connection: sqlite3.Connection, repo_id: int
) -> dict[str, object] | None:
    """Live progress for a repository, or the latest run's terminal progress.

    Live state is in memory. After a restart it is gone, so the latest
    ``index_runs`` row (already reconciled to failed/completed/cancelled) is the
    authoritative terminal snapshot.
    """
    live = scan_progress.live_payload(repo_id)
    if live is not None:
        return live

    row = connection.execute(
        "SELECT * FROM index_runs WHERE repo_id = ? ORDER BY id DESC LIMIT 1",
        (repo_id,),
    ).fetchone()
    if row is None:
        return None

    status = str(row["status"])
    terminal = status in {"completed", "failed", "cancelled"}
    phase = status if terminal else "queued"
    failed = status == "failed"
    return {
        "repo_id": repo_id,
        "run_id": int(row["id"]),
        "status": status,
        "phase": phase,
        "phase_label": scan_progress.PHASE_LABELS.get(phase, phase),
        "started_at": row["started_at"],
        "elapsed_seconds": _run_elapsed_seconds(row),
        "files_discovered": int(row["files_seen"]),
        "files_hashed": None,
        "files_staged": None,
        "files_parsed": int(row["files_parsed"]),
        "files_parse_failed": int(row["files_parse_failed"]),
        "symbols_extracted": int(row["symbols_extracted"]),
        "imports_extracted": int(row["imports_extracted"]),
        "dependencies_resolved": int(row["dependencies_resolved"]),
        "cancellation_requested": status == "cancelled",
        "publication_started": status == "completed",
        "error_code": "scan_failed" if failed else None,
        "error_message": (
            "The scan failed. Your previous index is still available."
            if failed
            else None
        ),
    }


def _run_elapsed_seconds(row: sqlite3.Row) -> float | None:
    started = row["started_at"]
    if not started:
        return None
    try:
        start = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
        finished = row["finished_at"]
        end = (
            datetime.fromisoformat(str(finished).replace("Z", "+00:00"))
            if finished
            else datetime.now(timezone.utc)
        )
    except (TypeError, ValueError):
        return None
    return round(max(0.0, (end - start).total_seconds()), 2)


def _forget_scan(repo_id: int, cancellation: ScanCancellation) -> None:
    cancellation.finish()
    with _lock:
        _active_repositories.discard(repo_id)
        _cancellations.pop(repo_id, None)


def _apply_test_delay(
    settings: Settings, delay_ms: int, cancellation: ScanCancellation
) -> None:
    """Pause before discovery for browser E2E cancellation coverage only.

    The delay is interruptible: each 50 ms slice checks the cancellation token,
    so a request accepted during the pause stops the worker immediately. Outside
    the ``test`` environment this is a no-op even if a caller passes a value.
    """
    if settings.environment != "test" or delay_ms <= 0:
        return
    deadline = time.monotonic() + min(delay_ms, 15_000) / 1000
    while True:
        cancellation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.05, remaining))


def _worker(
    repo_id: int,
    run_id: int,
    settings: Settings,
    cancellation: ScanCancellation,
    test_delay_ms: int = 0,
) -> None:
    try:
        if test_delay_ms > 0:
            _run_scan(repo_id, run_id, settings, cancellation, test_delay_ms)
        else:
            _run_scan(repo_id, run_id, settings, cancellation)
    except Exception as exc:  # pragma: no cover - exercised through failure paths
        logger.error(
            "scan_failed",
            extra={
                "event": "scan_failed",
                "repo_id": repo_id,
                "run_id": run_id,
                "error_type": type(exc).__name__,
            },
            exc_info=True,
        )
    finally:
        _forget_scan(repo_id, cancellation)


def _run_scan(
    repo_id: int,
    run_id: int,
    settings: Settings,
    cancellation: ScanCancellation,
    test_delay_ms: int = 0,
) -> None:
    with closing(connect(settings.database_path)) as connection:
        repo = connection.execute(
            "SELECT id, root_path, index_generation FROM repos WHERE id = ?", (repo_id,)
        ).fetchone()
        if repo is None:
            return

        root = Path(repo["root_path"])
        baseline_generation = int(repo["index_generation"])
        started = time.monotonic()

        connection.execute(
            "UPDATE index_runs SET status = 'running', started_at = "
            "(strftime('%Y-%m-%dT%H:%M:%fZ','now')) WHERE id = ?",
            (run_id,),
        )
        connection.execute("UPDATE repos SET status = 'indexing' WHERE id = ?", (repo_id,))
        connection.commit()
        scan_progress.start(repo_id, run_id)

        try:
            if test_delay_ms > 0:
                scan_progress.update(repo_id, run_id, phase="discovering")
                _apply_test_delay(settings, test_delay_ms, cancellation)
            _scan(
                connection,
                repo_id=repo_id,
                run_id=run_id,
                root=root,
                settings=settings,
                baseline_generation=baseline_generation,
                started=started,
                cancellation=cancellation,
            )
        except ScanCancelled:
            if connection.in_transaction:
                connection.rollback()
            scan_progress.finish(repo_id, run_id, "cancelled")
            try:
                mark_scan_cancelled(
                    connection,
                    repo_id=repo_id,
                    run_id=run_id,
                    baseline_generation=baseline_generation,
                )
            except Exception:  # pragma: no cover - best effort on a broken database
                logger.error(
                    "scan_cancellation_status_failed",
                    extra={
                        "event": "scan_cancellation_status_failed",
                        "repo_id": repo_id,
                        "run_id": run_id,
                    },
                )
            logger.info(
                "scan_cancelled",
                extra={
                    "event": "scan_cancelled",
                    "repo_id": repo_id,
                    "run_id": run_id,
                    "generation": baseline_generation,
                },
            )
            return
        except Exception as exc:
            if connection.in_transaction:
                connection.rollback()
            error_code = exc.code if isinstance(exc, AppError) else "scan_failed"
            error_message = (
                exc.message
                if isinstance(exc, AppError)
                else "The scan failed. Your previous index is still available."
            )
            scan_progress.finish(
                repo_id,
                run_id,
                "failed",
                error_code=error_code,
                error_message=error_message,
            )
            # Publication may already have committed. The committed snapshot is
            # authoritative: never relabel a completed run as failed or touch a
            # ready repository because a later step failed.
            if _publication_committed(
                connection,
                repo_id=repo_id,
                run_id=run_id,
            ):
                scan_progress.finish(repo_id, run_id, "completed")
                logger.error(
                    "scan_post_publication_failed",
                    extra={
                        "event": "scan_post_publication_failed",
                        "repo_id": repo_id,
                        "run_id": run_id,
                        "generation": baseline_generation,
                        "operation": "post_publication",
                        "error_type": type(exc).__name__,
                    },
                    exc_info=True,
                )
                return
            try:
                mark_scan_failed(
                    connection,
                    repo_id=repo_id,
                    run_id=run_id,
                    message=str(exc) or type(exc).__name__,
                    baseline_generation=baseline_generation,
                )
            except Exception:  # pragma: no cover - best effort on a broken database
                logger.error(
                    "scan_failure_status_failed",
                    extra={
                        "event": "scan_failure_status_failed",
                        "repo_id": repo_id,
                        "run_id": run_id,
                        "error_type": type(exc).__name__,
                    },
                )
            raise


def _scan(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    run_id: int,
    root: Path,
    settings: Settings,
    baseline_generation: int,
    started: float,
    cancellation: ScanCancellation,
) -> None:
    limits = ScanLimits(
        max_files=settings.max_files,
        max_depth=settings.max_depth,
        max_file_bytes=settings.max_file_bytes,
        extra_excluded_dirs=settings.exclude_dirs,
    )
    stats = ScanStats()
    files: dict[str, ScannedFile] = {}
    directories: list[ScannedDirectory] = []
    discovered_at = time.monotonic()
    scan_progress.update(repo_id, run_id, phase="discovering")

    for event, payload in iter_scan(root, limits, stats):
        # Checkpoint between directories and before each file batch.
        cancellation.check()
        if event == "directory":
            assert isinstance(payload, ScannedDirectory)
            directories.append(payload)
        else:
            assert isinstance(payload, list)
            for scanned_file in payload:
                files[scanned_file.rel_path] = scanned_file

    cancellation.check()
    scan_progress.update(
        repo_id, run_id, phase="hashing", files_discovered=len(files)
    )
    hashes = _hash_discovered_files(
        root,
        files,
        cancellation,
        on_progress=lambda hashed: scan_progress.update(
            repo_id, run_id, files_hashed=hashed
        ),
    )
    scan_progress.update(repo_id, run_id, phase="classifying")
    hashed_at = time.monotonic()

    previous = {
        str(row["rel_path"]): row
        for row in connection.execute(
            "SELECT id, rel_path, content_hash, language, import_count, size_bytes, mtime_ns "
            "FROM files WHERE repo_id = ?",
            (repo_id,),
        )
    }
    plan = plan_changes(
        [IndexedFile(rel_path=path, content_hash=row["content_hash"]) for path, row in previous.items()],
        [ObservedFile(rel_path=path, content_hash=digest) for path, digest in hashes.items()],
    )

    new_paths, modified, unchanged, deleted, renames = _resolve_plan(
        plan, hashes, previous, stats
    )

    known_paths = sorted((set(previous) - set(deleted)) | set(new_paths))
    file_set_changed = bool(new_paths or deleted)
    config_hashes = _config_hashes(root, directories)
    config_changed = config_hashes != _stored_config_hashes(connection, repo_id)
    reresolve = file_set_changed or config_changed
    staged_paths = [path for path in new_paths + modified if hashes.get(path) is not None]

    _write_progress(connection, run_id, stats)
    connection.execute(
        "UPDATE index_runs SET files_unchanged = ? WHERE id = ?",
        (len(unchanged), run_id),
    )
    connection.commit()

    staged_at = time.monotonic()
    scan_progress.update(repo_id, run_id, phase="staging")
    with staging_database(settings, repo_id, run_id) as staged:
        cancellation.check()
        staged_ids = _stage_files(staged, repo_id, run_id, files, hashes, staged_paths)
        scan_progress.update(
            repo_id, run_id, files_staged=len(staged_ids)
        )
        _stage_directories(
            staged,
            repo_id,
            directories,
            connection,
            stats.unreadable_paths,
            keep_all=stats.truncated,
        )
        staged.commit()

        scan_progress.update(repo_id, run_id, phase="parsing")
        intelligence = run_intelligence(
            staged,
            repo_id,
            root,
            run_id,
            settings,
            frozenset(staged_ids),
            targets=PathImportTargets(known_paths),
            cancel_check=cancellation.check,
            progress_callback=lambda stats: scan_progress.update(
                repo_id,
                run_id,
                files_parsed=stats.files_parsed,
                files_parse_failed=stats.files_failed,
                symbols_extracted=stats.symbols,
                imports_extracted=stats.imports,
                dependencies_resolved=stats.dependencies_resolved,
            ),
            collect_calls=True,
        )
        # A failed parse has no derived rows, so it must be retried even if the
        # bytes look unchanged next time (a read error may be transient).
        staged.execute(
            "UPDATE files SET content_hash = NULL WHERE repo_id = ? AND parse_status = 'failed'",
            (repo_id,),
        )
        cancellation.check()
        changed_importers: set[str] = set()
        if reresolve:
            scan_progress.update(repo_id, run_id, phase="resolving_imports")
            _stage_unchanged_importers(
                staged, connection, repo_id, root, known_paths, unchanged, previous
            )
            changed_importers = call_graph.changed_import_source_paths(
                staged, connection, repo_id=repo_id
            )
        cancellation.check()
        refresh_callers = call_graph.affected_caller_paths(
            connection,
            repo_id=repo_id,
            changed_paths=set(staged_paths),
            deleted_paths=set(deleted),
            changed_importer_paths=changed_importers,
        )
        call_graph.reparse_unchanged_callers(
            staged,
            connection,
            repo_id=repo_id,
            root=root,
            paths=refresh_callers,
            max_bytes=min(settings.max_file_bytes, 1_048_576),
            cancel_check=cancellation.check,
        )
        cancellation.check()
        call_stats = call_graph.resolve_staged_calls(
            staged,
            connection,
            repo_id=repo_id,
            root=root,
            known_paths=known_paths,
            staged_paths=set(staged_paths),
            cancel_check=cancellation.check,
        )
        staged.commit()
        logger.info(
            "call_graph_built",
            extra={
                "event": "call_graph_built",
                "repo_id": repo_id,
                "run_id": run_id,
                "call_sites": call_stats.call_sites,
                "resolved": call_stats.resolved,
                "unresolved": call_stats.unresolved,
                "ambiguous": call_stats.ambiguous,
                "refreshed_callers": len(refresh_callers),
            },
        )

        # Intelligence accumulated these while writing to staging. Publication
        # persists them with the snapshot so the completed run reflects exactly
        # the work whose results were committed.
        run_statistics = RunStatistics(
            files_parsed=intelligence.files_parsed,
            files_parse_failed=intelligence.files_failed,
            symbols_extracted=intelligence.symbols,
            imports_extracted=intelligence.imports,
            dependencies_resolved=intelligence.dependencies_resolved,
        )

        # Final checkpoint and the publication gate share one lock. If this
        # returns False a cancellation won and nothing is published; once it
        # returns True the scan is in the publishing phase, where requests are
        # reported as too_late and the transaction runs to completion.
        if not cancellation.begin_publication():
            raise ScanCancelled()
        scan_progress.update(
            repo_id, run_id, phase="publishing", publication_started=True
        )
        published_at = time.monotonic()
        try:
            result = publish(
                connection,
                staging_path(settings, repo_id, run_id),
                repo_id=repo_id,
                run_id=run_id,
                baseline_generation=baseline_generation,
                deleted_paths=deleted,
                truncated=stats.truncated,
                statistics=run_statistics,
            )
        finally:
            cancellation.finish()
        scan_progress.finish(repo_id, run_id, "completed")

    # Publication has committed. These follow-up writes are best effort: a
    # failure is reported with its own event and never rolls back the snapshot.
    _after_publication(
        connection,
        label="store_config_hashes",
        repo_id=repo_id,
        run_id=run_id,
        generation=result.generation,
        action=lambda: _store_config_hashes(connection, repo_id, config_hashes),
    )
    _after_publication(
        connection,
        label="refresh_unchanged_metadata",
        repo_id=repo_id,
        run_id=run_id,
        generation=result.generation,
        action=lambda: _refresh_unchanged_metadata(
            connection, repo_id, unchanged, files, previous
        ),
    )

    logger.info(
        "scan_completed",
        extra={
            "event": "scan_completed",
            "repo_id": repo_id,
            "run_id": run_id,
            "generation": result.generation,
            "files": result.files_total,
            "files_new": result.files_new,
            "files_modified": result.files_modified,
            "files_deleted": result.files_deleted,
            "files_unchanged": len(unchanged),
            "files_parsed": intelligence.files_parsed,
            "files_parse_failed": intelligence.files_failed,
            "symbols": result.symbols,
            "imports": result.edges,
            "reresolve_importers": reresolve,
            "config_changed": config_changed,
            "truncated": stats.truncated,
            "discover_ms": _elapsed_ms(started, discovered_at),
            "hash_ms": _elapsed_ms(discovered_at, hashed_at),
            "staging_ms": _elapsed_ms(staged_at, published_at),
            "publish_ms": _elapsed_ms(published_at, time.monotonic()),
            "total_ms": _elapsed_ms(started, time.monotonic()),
        },
    )


def _hash_discovered_files(
    root: Path,
    files: dict[str, ScannedFile],
    cancellation: ScanCancellation,
    *,
    on_progress: Callable[[int], None] | None = None,
) -> dict[str, str | None]:
    """Hash every discovered file, sequentially for small trees and pooled otherwise.

    ``observe_file`` still reads every byte and computes SHA-256; only the
    scheduling changes, so same-size and restored-mtime edits remain detected.
    """

    def observe(rel_path: str) -> ObservedFile:
        cancellation.check()
        return observe_file(rel_path, root / rel_path)

    if len(files) < _HASH_MIN_BATCH or _HASH_WORKERS == 1:
        hashes: dict[str, str | None] = {}
        for done, rel_path in enumerate(files, start=1):
            hashes[rel_path] = observe(rel_path).content_hash
            if on_progress is not None and done % 32 == 0:
                on_progress(done)
        return hashes

    hashes = {}
    executor = ThreadPoolExecutor(max_workers=_HASH_WORKERS)
    try:
        futures = {
            executor.submit(observe, rel_path): rel_path for rel_path in files
        }
        for done, future in enumerate(as_completed(futures), start=1):
            cancellation.check()
            hashes[futures[future]] = future.result().content_hash
            if on_progress is not None and done % 32 == 0:
                on_progress(done)
    except BaseException:
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    executor.shutdown(wait=True)
    return hashes


def _resolve_plan(
    plan: ChangePlan,
    hashes: dict[str, str | None],
    previous: dict[str, sqlite3.Row],
    stats: ScanStats,
) -> tuple[list[str], list[str], list[str], list[str], list]:
    """Turn the plan into publish inputs, honouring truncation and unreadable paths.

    A truncated discovery has not seen every file, so nothing may be treated as
    deleted. Files under an unreadable directory, and files whose hash could not
    be computed, must also keep their previous records.
    """
    unreadable = tuple(stats.unreadable_paths)
    new_paths = [path for path in plan.new if hashes.get(path) is not None]
    # Renamed new paths are always published. A truncated scan does not know
    # whether the old path still exists elsewhere in the unseen tree, so it only
    # suppresses the deletion; the duplicate resolves on the next complete scan.
    renames = list(plan.renamed)
    deleted: list[str] = [] if stats.truncated else list(plan.deleted)
    if not stats.truncated:
        deleted += [item.old_rel_path for item in renames]
    deleted = [
        path
        for path in dict.fromkeys(deleted)
        if not _is_under_unreadable(path, unreadable)
    ]
    new_paths += [item.new_rel_path for item in renames if hashes.get(item.new_rel_path) is not None]
    modified = [path for path in plan.modified if hashes.get(path) is not None]
    return new_paths, modified, list(plan.unchanged), deleted, renames


def _stage_files(
    staged: sqlite3.Connection,
    repo_id: int,
    run_id: int,
    files: dict[str, ScannedFile],
    hashes: dict[str, str | None],
    paths: Sequence[str],
) -> list[int]:
    ids: list[int] = []
    for rel_path in paths:
        scanned = files[rel_path]
        cursor = staged.execute(
            """
            INSERT INTO files (
                repo_id, rel_path, dir_path, name, ext, language, size_bytes, mtime_ns,
                content_hash, line_count, parse_status, parse_error, is_binary, is_generated,
                indexed_at, index_run_id, skip_reason, symbol_count, import_count, parse_duration_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL, 0, 0,
                      strftime('%Y-%m-%dT%H:%M:%fZ','now'), ?, ?, 0, 0, NULL)
            """,
            (
                repo_id,
                rel_path,
                scanned.dir_path,
                scanned.name,
                scanned.ext,
                scanned.language,
                scanned.size_bytes,
                scanned.mtime_ns,
                hashes[rel_path],
                scanned.parse_status,
                run_id,
                scanned.skip_reason,
            ),
        )
        ids.append(int(cursor.lastrowid))
    return ids


def _stage_directories(
    staged: sqlite3.Connection,
    repo_id: int,
    directories: list[ScannedDirectory],
    connection: sqlite3.Connection,
    unreadable_paths: Iterable[str],
    *,
    keep_all: bool = False,
) -> None:
    seen: set[str] = set()
    rows: list[tuple[object, ...]] = []
    for directory in directories:
        if directory.rel_path in seen:
            continue
        seen.add(directory.rel_path)
        rows.append(
            (repo_id, directory.rel_path, directory.parent_path, directory.name, directory.depth)
        )

    # Directories the scanner could not descend into keep their published rows.
    # A truncated discovery has not seen the whole tree, so it keeps them all.
    for row in connection.execute(
        "SELECT rel_path, parent_path, name, depth FROM directories WHERE repo_id = ?", (repo_id,)
    ):
        rel_path = str(row["rel_path"])
        if rel_path in seen:
            continue
        if not keep_all and not _is_under_unreadable(rel_path, unreadable_paths):
            continue
        seen.add(rel_path)
        rows.append((repo_id, rel_path, row["parent_path"], row["name"], int(row["depth"])))

    staged.executemany(
        "INSERT INTO directories (repo_id, rel_path, parent_path, name, depth) VALUES (?, ?, ?, ?, ?)",
        rows,
    )


def _stage_unchanged_importers(
    staged: sqlite3.Connection,
    connection: sqlite3.Connection,
    repo_id: int,
    root: Path,
    known_paths: Sequence[str],
    unchanged: Sequence[str],
    previous: dict[str, sqlite3.Row],
) -> list[str]:
    """Re-resolve imports of unchanged files from their stored declarations.

    The source is never read or parsed again; only the declarations recorded on
    their edges are replayed against the new file set. Returns the paths whose
    imports were re-staged, so their call sites can also be refreshed.
    """
    file_ids = {int(previous[path]["id"]) for path in unchanged if path in previous}
    declarations = _load_import_declarations(connection, repo_id, file_ids)
    if not declarations:
        return []
    resolver = ImportResolver(root, known_paths)
    # Build the canonical path set once for the whole scan. Constructing a
    # PathImportTargets per importer re-normalised every path each time and was
    # the dominant cost of file-set re-resolution.
    from app.indexer.intelligence import PathImportTargets

    targets = PathImportTargets(known_paths)
    for _file_id, (rel_path, language, imports) in declarations.items():
        stage_import_edges(
            staged,
            repo_id=repo_id,
            rel_path=rel_path,
            language=language,
            imports=imports,
            resolver=resolver,
            known_paths=list(known_paths),
            targets=targets,
        )
    return sorted({info[0] for info in declarations.values()})


def _refresh_unchanged_metadata(
    connection: sqlite3.Connection,
    repo_id: int,
    unchanged: Sequence[str],
    files: dict[str, ScannedFile],
    previous: dict[str, sqlite3.Row],
) -> None:
    """Keep size/mtime current for unchanged files without touching their content.

    Freshness uses these fields to decide which files need a hash check, so a
    stale mtime would force needless hashing on every request.
    """
    updates: list[tuple[int, int, int]] = []
    for path in unchanged:
        row = previous.get(path)
        scanned = files.get(path)
        if row is None or scanned is None:
            continue
        if int(row["size_bytes"]) != scanned.size_bytes or int(row["mtime_ns"]) != scanned.mtime_ns:
            updates.append((scanned.size_bytes, scanned.mtime_ns, int(row["id"])))
    if not updates:
        return
    connection.executemany(
        "UPDATE files SET size_bytes = ?, mtime_ns = ? WHERE id = ? AND repo_id = ?",
        [(size, mtime, file_id, repo_id) for size, mtime, file_id in updates],
    )
    connection.commit()


def _publication_committed(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    run_id: int,
) -> bool:
    """True when this run already published a generation to the main database.

    Only this run's own completed status proves publication: another scan may
    have advanced the repository generation while this one was still staging,
    and that must still be handled as a failure or generation conflict.
    """
    row = connection.execute(
        "SELECT status FROM index_runs WHERE id = ? AND repo_id = ?",
        (run_id, repo_id),
    ).fetchone()
    if row is None:
        return False
    return str(row["status"]) == "completed"


def _after_publication(
    connection: sqlite3.Connection,
    *,
    label: str,
    repo_id: int,
    run_id: int,
    generation: int,
    action: Callable[[], None],
) -> None:
    """Run a post-publication follow-up without misreporting the committed scan."""
    try:
        action()
    except Exception as exc:
        if connection.in_transaction:
            connection.rollback()
        logger.error(
            "scan_post_publication_failed",
            extra={
                "event": "scan_post_publication_failed",
                "repo_id": repo_id,
                "run_id": run_id,
                "generation": generation,
                "operation": label,
                "error_type": type(exc).__name__,
            },
            exc_info=True,
        )


def _config_hashes(root: Path, directories: Iterable[ScannedDirectory]) -> dict[str, str]:
    digests: dict[str, str] = {}
    for directory in directories:
        base = root / directory.rel_path if directory.rel_path else root
        for name in CONFIG_FILE_NAMES:
            path = base / name
            try:
                if not path.is_file():
                    continue
                digests[f"{directory.rel_path}/{name}" if directory.rel_path else name] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
            except OSError:
                continue
    return digests


def _stored_config_hashes(connection: sqlite3.Connection, repo_id: int) -> dict[str, str]:
    row = connection.execute(
        "SELECT value_json FROM settings WHERE key = ?", (_CONFIG_KEY.format(repo_id=repo_id),)
    ).fetchone()
    if row is None:
        return {}
    try:
        value = json.loads(row["value_json"])
    except (TypeError, ValueError):
        return {}
    return {str(key): str(digest) for key, digest in value.items()} if isinstance(value, dict) else {}


def _store_config_hashes(
    connection: sqlite3.Connection, repo_id: int, digests: dict[str, str]
) -> None:
    connection.execute(
        """
        INSERT INTO settings (key, value_json, updated_at)
        VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        ON CONFLICT(key) DO UPDATE SET
            value_json = excluded.value_json, updated_at = excluded.updated_at
        """,
        (_CONFIG_KEY.format(repo_id=repo_id), json.dumps(digests, sort_keys=True)),
    )
    connection.commit()


def reconcile_interrupted_scans(connection: sqlite3.Connection) -> int:
    """Mark runs left behind by a previous process as failed.

    The scan worker is an in-process thread, so a restart cannot resume it.
    Without this, the UI would poll a run that will never finish. A repository
    that already has a published snapshot keeps serving it, so its status goes
    back to ``ready`` rather than ``error``.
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
    connection.execute(
        """
        UPDATE repos
        SET status = CASE
            WHEN index_generation > 0 OR file_count > 0 OR last_indexed_at IS NOT NULL
                THEN 'ready'
            ELSE 'error'
        END
        WHERE status = 'indexing'
        """
    )
    connection.commit()
    return int(cursor.rowcount)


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


def _load_import_declarations(
    connection: sqlite3.Connection,
    repo_id: int,
    file_ids: set[int],
) -> dict[int, tuple[str, str, list[ParsedImport]]]:
    """Rebuild stored import declarations so they can be re-resolved without parsing."""
    declarations: dict[int, tuple[str, str, list[ParsedImport]]] = {}
    if not file_ids:
        return declarations
    rows = connection.execute(
        """
        SELECT e.id, e.src_file_id, f.rel_path, f.language, e.kind, e.target_specifier,
               e.imported_name, e.alias, e.import_type, e.is_type_only, e.line, e.col
        FROM edges e
        JOIN files f ON f.id = e.src_file_id
        WHERE e.repo_id = ? AND e.kind IN ('imports', 're_exports')
        ORDER BY e.id
        """,
        (repo_id,),
    ).fetchall()
    for row in rows:
        file_id = int(row["src_file_id"])
        if file_id not in file_ids:
            continue
        entry = declarations.setdefault(
            file_id, (str(row["rel_path"]), str(row["language"]), [])
        )
        entry[2].append(
            ParsedImport(
                module=str(row["target_specifier"]),
                imported_name=row["imported_name"],
                alias=row["alias"],
                import_type=str(row["import_type"]),
                is_type_only=bool(row["is_type_only"]),
                line=int(row["line"]),
                col=int(row["col"]),
                kind=str(row["kind"]),
            )
        )
    return declarations


def _is_under_unreadable(path: str, unreadable: Iterable[str]) -> bool:
    """True when ``path`` is, or lies under, a path the scanner could not read."""
    return any(root == "" or path == root or path.startswith(f"{root}/") for root in unreadable)


def _elapsed_ms(start: float, end: float) -> int:
    return int((end - start) * 1000)
