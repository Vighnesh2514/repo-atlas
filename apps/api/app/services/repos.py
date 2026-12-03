"""Repository registration and read models."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.ai.consent import delete_consent
from app.ai.review_report_store import clear_repository_reports
from app.core.config import Settings
from app.core.errors import AppError
from app.core.paths import (
    normalize_directory,
    normalize_relative_path,
    relative_to_posix,
    resolve_within_root,
)
from app.core.security import looks_like_secret_text
from app.analysis.graph_cache import invalidate_repository
from app.indexer.filters import looks_binary

_REPO_COLUMNS = """
    id, name, root_path, is_git, git_branch, status, created_at, last_indexed_at,
    index_generation, file_count, directory_count, supported_file_count, total_size_bytes,
    symbol_count, import_count, dependency_count
"""


def repository_to_dict(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "root_path": row["root_path"],
        "is_git": bool(row["is_git"]),
        "git_branch": row["git_branch"],
        "status": row["status"],
        "created_at": row["created_at"],
        "last_indexed_at": row["last_indexed_at"],
        "index_generation": int(row["index_generation"]),
        "file_count": int(row["file_count"]),
        "directory_count": int(row["directory_count"]),
        "supported_file_count": int(row["supported_file_count"]),
        "total_size_bytes": int(row["total_size_bytes"]),
        "symbol_count": int(row["symbol_count"]),
        "import_count": int(row["import_count"]),
        "dependency_count": int(row["dependency_count"]),
    }


def run_to_dict(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "repo_id": int(row["repo_id"]),
        "status": row["status"],
        "trigger": row["trigger"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "files_seen": int(row["files_seen"]),
        "files_indexed": int(row["files_indexed"]),
        "directories_seen": int(row["directories_seen"]),
        "skipped_directories": int(row["skipped_directories"]),
        "skipped_files": int(row["skipped_files"]),
        "truncated": bool(row["truncated"]),
        "error_message": row["error_message"],
        "files_parsed": int(row["files_parsed"]),
        "files_parse_failed": int(row["files_parse_failed"]),
        "symbols_extracted": int(row["symbols_extracted"]),
        "imports_extracted": int(row["imports_extracted"]),
        "dependencies_resolved": int(row["dependencies_resolved"]),
    }


def create_repository(
    connection: sqlite3.Connection, raw_path: str, settings: Settings
) -> dict[str, object]:
    root = normalize_directory(raw_path)

    existing = connection.execute(
        "SELECT id FROM repos WHERE root_path = ? COLLATE NOCASE", (str(root),)
    ).fetchone()
    if existing is not None:
        raise AppError(
            "This repository is already registered.",
            code="repository_exists",
            status_code=409,
            details={"repository_id": int(existing["id"])},
        )

    name = root.name or root.drive.rstrip("\\/:") or str(root)
    is_git = 1 if (root / ".git").exists() else 0

    try:
        cursor = connection.execute(
            "INSERT INTO repos (name, root_path, is_git, status) VALUES (?, ?, ?, 'new')",
            (name, str(root), is_git),
        )
        connection.commit()
    except sqlite3.IntegrityError as exc:
        # Lost a race with another registration of the same path.
        duplicate = connection.execute(
            "SELECT id FROM repos WHERE root_path = ? COLLATE NOCASE", (str(root),)
        ).fetchone()
        details = {"repository_id": int(duplicate["id"])} if duplicate else None
        raise AppError(
            "This repository is already registered.",
            code="repository_exists",
            status_code=409,
            details=details,
        ) from exc

    return get_repository(connection, int(cursor.lastrowid))


def list_repositories(connection: sqlite3.Connection) -> list[dict[str, object]]:
    rows = connection.execute(
        f"""
        SELECT {_REPO_COLUMNS} FROM repos
        ORDER BY COALESCE(last_indexed_at, created_at) DESC, id DESC
        """
    ).fetchall()
    return [repository_to_dict(row) for row in rows]


def get_repository(connection: sqlite3.Connection, repo_id: int) -> dict[str, object]:
    row = connection.execute(
        f"SELECT {_REPO_COLUMNS} FROM repos WHERE id = ?", (repo_id,)
    ).fetchone()
    if row is None:
        raise AppError("Repository not found.", code="repository_not_found", status_code=404)
    return repository_to_dict(row)


def get_repository_row(connection: sqlite3.Connection, repo_id: int) -> sqlite3.Row:
    row = connection.execute("SELECT * FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if row is None:
        raise AppError("Repository not found.", code="repository_not_found", status_code=404)
    return row


def ensure_current_generation(
    connection: sqlite3.Connection,
    repo_id: int,
    expected_generation: int | None,
) -> int:
    """Reject requests carrying identifiers from an older published generation.

    Call this as the first read on a request connection: the read transaction is
    deferred until that point, so the generation check and every later read in
    the handler observe the same snapshot.
    """
    row = connection.execute(
        "SELECT index_generation FROM repos WHERE id = ?", (repo_id,)
    ).fetchone()
    if row is None:
        raise AppError("Repository not found.", code="repository_not_found", status_code=404)
    current = int(row["index_generation"])
    if expected_generation is not None and expected_generation != current:
        raise AppError(
            "The repository index changed. Refresh the data and try again.",
            code="stale_generation",
            status_code=409,
            details={
                "expected_generation": expected_generation,
                "current_generation": current,
            },
        )
    return current


def delete_repository(connection: sqlite3.Connection, repo_id: int) -> None:
    get_repository_row(connection, repo_id)
    delete_consent(connection, repo_id)
    connection.execute("DELETE FROM repos WHERE id = ?", (repo_id,))
    connection.commit()
    invalidate_repository(repo_id)
    from app.analysis.test_impact import invalidate_test_catalog

    invalidate_test_catalog(repo_id)
    clear_repository_reports(repo_id)


def latest_scan(connection: sqlite3.Connection, repo_id: int) -> dict[str, object] | None:
    get_repository_row(connection, repo_id)
    row = connection.execute(
        "SELECT * FROM index_runs WHERE repo_id = ? ORDER BY id DESC LIMIT 1", (repo_id,)
    ).fetchone()
    return run_to_dict(row) if row is not None else None


def get_tree(
    connection: sqlite3.Connection, repo_id: int, raw_dir: str
) -> dict[str, object]:
    repository = get_repository_row(connection, repo_id)
    segments = normalize_relative_path(raw_dir, allow_empty=True)
    rel_dir = relative_to_posix(segments)

    if rel_dir:
        directory = connection.execute(
            "SELECT id FROM directories WHERE repo_id = ? AND rel_path = ?",
            (repo_id, rel_dir),
        ).fetchone()
        if directory is None:
            raise AppError(
                "That directory is not part of the index.",
                code="directory_not_found",
                status_code=404,
            )

    directory_rows = connection.execute(
        """
        SELECT name, rel_path, file_count, child_dir_count
        FROM directories
        WHERE repo_id = ? AND parent_path = ? AND rel_path <> ''
        ORDER BY name COLLATE NOCASE
        """,
        (repo_id, rel_dir),
    ).fetchall()

    file_rows = connection.execute(
        """
        SELECT name, rel_path, size_bytes, ext, language, parse_status, skip_reason
        FROM files
        WHERE repo_id = ? AND dir_path = ?
        ORDER BY name COLLATE NOCASE
        """,
        (repo_id, rel_dir),
    ).fetchall()

    entries: list[dict[str, object]] = []
    for row in directory_rows:
        entries.append(
            {
                "type": "directory",
                "name": row["name"],
                "path": row["rel_path"],
                "file_count": int(row["file_count"]),
                "directory_count": int(row["child_dir_count"]),
                "child_count": int(row["file_count"]) + int(row["child_dir_count"]),
            }
        )
    for row in file_rows:
        entries.append(
            {
                "type": "file",
                "name": row["name"],
                "path": row["rel_path"],
                "size_bytes": int(row["size_bytes"]),
                "ext": row["ext"],
                "language": row["language"],
                "parse_status": row["parse_status"],
                "skip_reason": row["skip_reason"],
            }
        )

    return {
        "repo_id": int(repository["id"]),
        "path": rel_dir,
        "indexed": repository["status"] == "ready",
        "entries": entries,
    }


def search_files(
    connection: sqlite3.Connection, repo_id: int, query: str, limit: int = 20
) -> list[dict[str, object]]:
    get_repository_row(connection, repo_id)

    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    rows = connection.execute(
        """
        SELECT name, rel_path, size_bytes, language
        FROM files
        WHERE repo_id = ?
          AND (name LIKE ? ESCAPE '\\' OR rel_path LIKE ? ESCAPE '\\')
        ORDER BY length(rel_path), rel_path COLLATE NOCASE
        LIMIT ?
        """,
        (repo_id, pattern, pattern, limit),
    ).fetchall()

    return [
        {
            "name": row["name"],
            "path": row["rel_path"],
            "size_bytes": int(row["size_bytes"]),
            "language": row["language"],
        }
        for row in rows
    ]


def get_file_row(
    connection: sqlite3.Connection, repo_id: int, raw_path: str
) -> sqlite3.Row:
    get_repository_row(connection, repo_id)
    segments = normalize_relative_path(raw_path)
    rel_path = relative_to_posix(segments)

    row = connection.execute(
        "SELECT * FROM files WHERE repo_id = ? AND rel_path = ?", (repo_id, rel_path)
    ).fetchone()
    if row is None:
        raise AppError(
            "That file is not part of the index.",
            code="file_not_found",
            status_code=404,
        )
    return row


def read_file(
    settings: Settings, repository: sqlite3.Row, file_row: sqlite3.Row
) -> dict[str, object]:
    root = Path(repository["root_path"])
    segments = tuple(str(file_row["rel_path"]).split("/"))
    resolved = resolve_within_root(root, segments)

    if not resolved.is_file():
        raise AppError(
            "The file no longer exists on disk. Rescan the repository.",
            code="file_not_found",
            status_code=404,
        )

    max_bytes = settings.max_file_bytes
    try:
        size = resolved.stat().st_size
    except OSError as exc:
        raise AppError("The file could not be read.", code="permission_denied", status_code=403) from exc

    if file_row["skip_reason"] == "too_large" or size > max_bytes:
        raise AppError(
            f"This file exceeds the {max_bytes} byte read limit.",
            code="file_too_large",
            status_code=413,
            details={"max_bytes": max_bytes, "size_bytes": size},
        )

    try:
        with resolved.open("rb") as handle:
            head = handle.read(8192)
            if looks_binary(head):
                raise AppError(
                    "Binary files are not displayed.",
                    code="binary_file",
                    status_code=415,
                )
            handle.seek(0)
            raw = handle.read(max_bytes + 1)
    except AppError:
        raise
    except PermissionError as exc:
        raise AppError("Permission denied while reading the file.", code="permission_denied", status_code=403) from exc
    except OSError as exc:
        raise AppError("The file could not be read.", code="file_not_found", status_code=404) from exc

    if len(raw) > max_bytes:
        raise AppError(
            "This file exceeds the read limit.",
            code="file_too_large",
            status_code=413,
            details={"max_bytes": max_bytes, "size_bytes": len(raw)},
        )

    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError:
        content = raw.decode("latin-1")

    if looks_like_secret_text(content[:16_384]):
        raise AppError(
            "This file looks like it contains credentials and is not displayed.",
            code="sensitive_file",
            status_code=403,
        )

    line_count = content.count("\n") + (1 if content and not content.endswith("\n") else 0)

    return {
        "repo_id": int(repository["id"]),
        "path": file_row["rel_path"],
        "name": file_row["name"],
        "language": file_row["language"],
        "extension": file_row["ext"],
        "size_bytes": len(raw),
        "line_count": line_count,
        "content": content,
        "parse_status": file_row["parse_status"],
        "parse_error": file_row["parse_error"],
        "symbol_count": int(file_row["symbol_count"]),
        "import_count": int(file_row["import_count"]),
    }
