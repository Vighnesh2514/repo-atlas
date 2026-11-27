"""Index-freshness detection for change impact analysis.

The index is a snapshot of the working tree at the last successful scan. This
module compares that snapshot with the current filesystem without mutating it.
It never assumes that a completed re-index happened after a working-tree edit.

Content verification is intentionally conservative:

- every changed indexed file is hashed, even when size and mtime are unchanged;
- all indexed files are hashed when the repository fits a bounded budget;
- when the budget is exceeded, the report is ``partially_current`` and never
  claims that the content snapshot was fully verified.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.core.config import Settings
from app.core.errors import AppError
from app.core.paths import resolve_within_root
from app.indexer.chunks import hash_source
from app.indexer.filters import language_for
from app.indexer.service import is_scanning

CURRENT = "current"
PARTIALLY_CURRENT = "partially_current"
STALE = "stale"
UNAVAILABLE = "unavailable"

_MAX_CHECKED_FILES = 20_000
_MAX_STALE_FILES = 100
_MAX_STALE_BEFORE_STALE_STATE = 50
_MAX_HASH_FILES = 5_000
_MAX_HASH_BYTES = 16 * 1024 * 1024


def _read_bounded(path: Path, max_bytes: int) -> bytes | None:
    try:
        if not path.is_file():
            return None
        size = path.stat().st_size
        if size > max_bytes:
            return None
        with path.open("rb") as handle:
            source = handle.read(max_bytes + 1)
    except OSError:
        return None
    if len(source) > max_bytes:
        return None
    return source


def _stale_entry(path: str, reason: str, *, graph: bool) -> dict[str, object]:
    components = ["ast", "symbols"]
    if graph:
        components.append("dependency_graph")
    return {"path": path, "reason": reason, "components": components}


def _unavailable_payload(
    *,
    repo_id: int,
    generation: int,
    last_indexed_at: str | None,
    file_count: int,
) -> dict[str, object]:
    return {
        "state": UNAVAILABLE,
        "checked_files": 0,
        "total_indexed_files": file_count,
        "stale_count": 0,
        "stale_files": [],
        "truncated": False,
        "scan_in_progress": is_scanning(repo_id),
        "reindex_recommended": True,
        "generation": generation,
        "last_indexed_at": last_indexed_at,
        "content_verified": False,
        "verified_files": 0,
        "hash_checked_files": 0,
        "hash_budget_bytes": _MAX_HASH_BYTES,
        "message": (
            "No successful index is available. Changed files can still be "
            "inspected, but dependency and test impact cannot be verified."
        ),
    }


def detect_freshness(
    connection: sqlite3.Connection,
    repo_id: int,
    root: Path,
    *,
    changed_paths: list[str],
    settings: Settings,
) -> dict[str, object]:
    repo = connection.execute(
        """
        SELECT status, last_indexed_at, index_generation, file_count
        FROM repos WHERE id = ?
        """,
        (repo_id,),
    ).fetchone()
    if repo is None:
        raise AppError("Repository not found.", code="repository_not_found", status_code=404)

    generation = int(repo["index_generation"])
    last_indexed_at = repo["last_indexed_at"]
    status = str(repo["status"])
    has_snapshot = last_indexed_at is not None and generation >= 1
    if not has_snapshot or status not in {"ready", "indexing"}:
        return _unavailable_payload(
            repo_id=repo_id,
            generation=generation,
            last_indexed_at=last_indexed_at,
            file_count=int(repo["file_count"]),
        )

    latest_run = connection.execute(
        "SELECT status FROM index_runs WHERE repo_id = ? ORDER BY id DESC LIMIT 1",
        (repo_id,),
    ).fetchone()
    scan_in_progress = is_scanning(repo_id) or (
        latest_run is not None and str(latest_run["status"]) in {"queued", "running"}
    )

    total_row = connection.execute(
        """
        SELECT COUNT(*) AS count FROM files
        WHERE repo_id = ? AND language IS NOT NULL AND skip_reason IS NULL
        """,
        (repo_id,),
    ).fetchone()
    total_indexed = int(total_row["count"]) if total_row is not None else 0
    rows = connection.execute(
        """
        SELECT rel_path, size_bytes, mtime_ns, content_hash, import_count
        FROM files
        WHERE repo_id = ? AND language IS NOT NULL AND skip_reason IS NULL
        ORDER BY rel_path COLLATE NOCASE
        LIMIT ?
        """,
        (repo_id, _MAX_CHECKED_FILES),
    ).fetchall()
    indexed_paths = {str(row["rel_path"]) for row in rows}
    changed_indexed = {path for path in changed_paths if path in indexed_paths}

    # Hash changed files first. If the budget is exhausted, normal files are
    # reported as partially verified rather than hiding a changed-file check.
    rows = sorted(
        rows,
        key=lambda row: (
            0 if str(row["rel_path"]) in changed_indexed else 1,
            str(row["rel_path"]).casefold(),
        ),
    )

    stale: list[dict[str, object]] = []
    stale_paths: set[str] = set()

    def add_stale(path: str, reason: str, *, graph: bool) -> None:
        if path in stale_paths:
            return
        stale_paths.add(path)
        if len(stale) < _MAX_STALE_FILES:
            stale.append(_stale_entry(path, reason, graph=graph))

    total_bytes = sum(int(row["size_bytes"]) for row in rows)
    full_content_check = (
        total_indexed == len(rows)
        and len(rows) <= _MAX_HASH_FILES
        and total_bytes <= _MAX_HASH_BYTES
    )

    max_bytes = max(1, settings.max_file_bytes)
    hash_files = 0
    hash_bytes = 0
    verified_files = 0
    unverified_files = 0
    verification_truncated = False

    for row in rows:
        rel_path = str(row["rel_path"])
        try:
            target = resolve_within_root(root, tuple(rel_path.split("/")))
        except (AppError, OSError, ValueError):
            add_stale(rel_path, "The indexed path is no longer safe to inspect.", graph=True)
            continue
        try:
            stat = target.stat()
        except OSError:
            add_stale(rel_path, "The indexed file is missing from the working tree.", graph=True)
            continue

        changed = rel_path in changed_indexed
        metadata_diff = (
            int(stat.st_size) != int(row["size_bytes"])
            or int(stat.st_mtime_ns) != int(row["mtime_ns"])
        )
        if not (full_content_check or changed or metadata_diff):
            unverified_files += 1
            continue

        stored_hash = row["content_hash"]
        if not stored_hash:
            add_stale(
                rel_path,
                "No stored content fingerprint is available, so the indexed content cannot be verified.",
                graph=int(row["import_count"]) > 0,
            )
            continue

        current_size = int(stat.st_size)
        if (
            hash_files >= _MAX_HASH_FILES
            or hash_bytes + current_size > _MAX_HASH_BYTES
        ):
            verification_truncated = True
            if changed or metadata_diff:
                add_stale(
                    rel_path,
                    "The file could not be content-verified within the bounded freshness budget.",
                    graph=int(row["import_count"]) > 0,
                )
            else:
                unverified_files += 1
            continue

        hash_files += 1
        hash_bytes += current_size
        source = _read_bounded(target, max_bytes)
        if source is None:
            add_stale(
                rel_path,
                "The file could not be read for content verification.",
                graph=int(row["import_count"]) > 0,
            )
            continue
        if hash_source(source) == stored_hash:
            verified_files += 1
            continue
        add_stale(
            rel_path,
            "The file content differs from the last successful index.",
            graph=int(row["import_count"]) > 0,
        )

    for path in changed_paths:
        if path in indexed_paths:
            continue
        name = path.rsplit("/", 1)[-1]
        if language_for(name) is None:
            continue
        try:
            target = resolve_within_root(root, tuple(path.split("/")))
        except (AppError, OSError, ValueError):
            continue
        if target.is_file():
            add_stale(
                path,
                "The changed file is not present in the last successful index.",
                graph=True,
            )

    truncated = (
        total_indexed > len(rows)
        or verification_truncated
    )
    content_verified = (
        total_indexed == len(rows)
        and not verification_truncated
        and unverified_files == 0
        and verified_files == total_indexed
    )
    stale_count = len(stale_paths)
    reported_truncated = stale_count > len(stale)

    if status == "indexing" or scan_in_progress:
        state = STALE
        message = (
            "The repository is being re-indexed. Impact is computed from a "
            "previous snapshot and must not be treated as verified current impact."
        )
    elif stale_count > _MAX_STALE_BEFORE_STALE_STATE:
        state = STALE
        message = (
            f"{stale_count} indexed files differ from the working tree. The index "
            "is too far out of date for reliable impact analysis; re-index before "
            "relying on these results."
        )
    elif stale_count > 0:
        state = PARTIALLY_CURRENT
        message = (
            f"{stale_count} indexed file(s) differ from the working tree. "
            "Impact is based on the last successful index and is not verified "
            "as current for those files."
        )
    elif not content_verified:
        state = PARTIALLY_CURRENT
        if verification_truncated:
            message = (
                "Content verification reached the bounded freshness budget. "
                f"{verified_files} of {total_indexed} indexed files were fully "
                "verified; the remaining files were not hashed. This report is "
                "not claimed as current."
            )
        else:
            message = (
                f"Content was verified for {verified_files} of {total_indexed} "
                "indexed files. The remaining files were not fully verified, so "
                "this report is not claimed as current."
            )
    else:
        state = CURRENT
        message = "The index matches the current working-tree content for checked files."

    return {
        "state": state,
        "checked_files": len(rows),
        "total_indexed_files": total_indexed,
        "stale_count": stale_count,
        "stale_files": stale,
        "truncated": truncated or reported_truncated,
        "scan_in_progress": scan_in_progress,
        "reindex_recommended": state != CURRENT,
        "generation": generation,
        "last_indexed_at": last_indexed_at,
        "content_verified": content_verified,
        "verified_files": verified_files,
        "hash_checked_files": hash_files,
        "hash_budget_bytes": _MAX_HASH_BYTES,
        "message": message,
    }
