"""Read models for symbols, imports, dependencies and index statistics."""

from __future__ import annotations

import json
import sqlite3

from app.core.errors import AppError
from app.core.paths import normalize_relative_path, relative_to_posix
from app.services.repos import get_repository_row, latest_scan

_SYMBOL_COLUMNS = """
    s.id, s.repo_id, s.file_id, f.rel_path AS file_path, s.parent_symbol_id,
    s.name, s.qualname, s.kind, s.start_line, s.start_col, s.end_line, s.end_col,
    s.signature, s.is_exported, s.doc, s.visibility, s.parameters_json, s.language
"""


def _file_for_path(connection: sqlite3.Connection, repo_id: int, raw_path: str) -> sqlite3.Row:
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


def _like(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _symbol_to_dict(row: sqlite3.Row) -> dict[str, object]:
    try:
        parameters = json.loads(row["parameters_json"]) if row["parameters_json"] else []
    except (TypeError, ValueError):
        parameters = []
    return {
        "id": int(row["id"]),
        "repo_id": int(row["repo_id"]),
        "file_id": int(row["file_id"]),
        "file_path": row["file_path"],
        "parent_id": int(row["parent_symbol_id"]) if row["parent_symbol_id"] else None,
        "name": row["name"],
        "qualname": row["qualname"],
        "kind": row["kind"],
        "start_line": int(row["start_line"]),
        "start_col": int(row["start_col"]),
        "end_line": int(row["end_line"]),
        "end_col": int(row["end_col"]),
        "signature": row["signature"],
        "is_exported": bool(row["is_exported"]),
        "visibility": row["visibility"],
        "parameters": parameters if isinstance(parameters, list) else [],
        "language": row["language"],
        "doc": row["doc"],
    }


def list_symbols(
    connection: sqlite3.Connection,
    repo_id: int,
    *,
    path: str | None = None,
    query: str | None = None,
    kind: str | None = None,
    limit: int = 200,
) -> dict[str, object]:
    get_repository_row(connection, repo_id)

    clauses = ["s.repo_id = ?"]
    params: list[object] = [repo_id]
    file_row: sqlite3.Row | None = None

    if path:
        file_row = _file_for_path(connection, repo_id, path)
        clauses.append("s.file_id = ?")
        params.append(int(file_row["id"]))
    if kind:
        clauses.append("s.kind = ?")
        params.append(kind)
    if query:
        pattern = _like(query)
        clauses.append("(s.name LIKE ? ESCAPE '\\' OR s.qualname LIKE ? ESCAPE '\\')")
        params.extend([pattern, pattern])

    where = " AND ".join(clauses)

    total = connection.execute(
        f"SELECT COUNT(*) AS count FROM symbols s WHERE {where}", params
    ).fetchone()

    rows = connection.execute(
        f"""
        SELECT {_SYMBOL_COLUMNS}
        FROM symbols s
        JOIN files f ON f.id = s.file_id
        WHERE {where}
        ORDER BY f.rel_path COLLATE NOCASE, s.start_line, s.start_col, s.id
        LIMIT ?
        """,
        [*params, limit],
    ).fetchall()

    file_meta = None
    if file_row is not None:
        file_meta = {
            "path": file_row["rel_path"],
            "parse_status": file_row["parse_status"],
            "parse_error": file_row["parse_error"],
            "symbol_count": int(file_row["symbol_count"]),
            "import_count": int(file_row["import_count"]),
        }

    return {
        "repo_id": repo_id,
        "file": file_meta,
        "total": int(total["count"]),
        "symbols": [_symbol_to_dict(row) for row in rows],
    }


def _import_row(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "module": row["target_specifier"],
        "imported_name": row["imported_name"],
        "alias": row["alias"],
        "import_type": row["import_type"],
        "is_type_only": bool(row["is_type_only"]),
        "kind": row["kind"],
        "line": int(row["line"]),
        "col": int(row["col"]),
        "status": row["status"],
        "confidence": row["confidence"],
        "resolution": row["resolution"],
        "reason": row["reason"],
        # `path` is always the file that declares the import, so an inbound
        # query points at the dependent file rather than the queried one.
        "path": row["src_path"],
        "target_path": row["dst_path"],
    }


def list_imports(
    connection: sqlite3.Connection,
    repo_id: int,
    *,
    path: str,
    limit: int = 500,
) -> dict[str, object]:
    get_repository_row(connection, repo_id)
    file_row = _file_for_path(connection, repo_id, path)

    rows = connection.execute(
        """
        SELECT e.*, src.rel_path AS src_path, dst.rel_path AS dst_path
        FROM edges e
        JOIN files src ON src.id = e.src_file_id
        LEFT JOIN files dst ON dst.id = e.dst_file_id
        WHERE e.repo_id = ? AND e.src_file_id = ?
          AND e.kind IN ('imports', 're_exports')
        ORDER BY e.line, e.col, e.id
        LIMIT ?
        """,
        (repo_id, int(file_row["id"]), limit),
    ).fetchall()

    return {
        "repo_id": repo_id,
        "path": file_row["rel_path"],
        "total": len(rows),
        "imports": [_import_row(row) for row in rows],
    }


def get_dependencies(
    connection: sqlite3.Connection,
    repo_id: int,
    *,
    path: str,
    direction: str = "outbound",
    limit: int = 500,
) -> dict[str, object]:
    get_repository_row(connection, repo_id)
    file_row = _file_for_path(connection, repo_id, path)
    file_id = int(file_row["id"])

    dependencies: list[dict[str, object]] = []

    if direction in {"outbound", "both"}:
        rows = connection.execute(
            """
            SELECT e.*, src.rel_path AS src_path, dst.rel_path AS dst_path
            FROM edges e
            JOIN files src ON src.id = e.src_file_id
            LEFT JOIN files dst ON dst.id = e.dst_file_id
            WHERE e.repo_id = ? AND e.src_file_id = ?
              AND e.kind IN ('imports', 're_exports')
            ORDER BY e.line, e.col, e.id
            LIMIT ?
            """,
            (repo_id, file_id, limit),
        ).fetchall()
        dependencies.extend(_import_row(row) for row in rows)

    if direction in {"inbound", "both"}:
        rows = connection.execute(
            """
            SELECT e.*, src.rel_path AS src_path, dst.rel_path AS dst_path
            FROM edges e
            JOIN files src ON src.id = e.src_file_id
            LEFT JOIN files dst ON dst.id = e.dst_file_id
            WHERE e.repo_id = ? AND e.dst_file_id = ? AND e.status = 'resolved'
            ORDER BY src.rel_path COLLATE NOCASE, e.line, e.col, e.id
            LIMIT ?
            """,
            (repo_id, file_id, limit),
        ).fetchall()
        dependencies.extend(_import_row(row) for row in rows)

    summary = {"total": len(dependencies), "resolved": 0, "unresolved": 0, "external": 0, "ambiguous": 0}
    for item in dependencies:
        status = str(item["status"])
        if status in summary:
            summary[status] += 1

    return {
        "repo_id": repo_id,
        "path": file_row["rel_path"],
        "direction": direction,
        "summary": summary,
        "dependencies": dependencies,
    }


def get_statistics(connection: sqlite3.Connection, repo_id: int) -> dict[str, object]:
    get_repository_row(connection, repo_id)

    file_counts = connection.execute(
        """
        SELECT COUNT(*) AS total,
               COALESCE(SUM(CASE WHEN language IS NOT NULL THEN 1 ELSE 0 END), 0) AS supported,
               COALESCE(SUM(CASE WHEN parse_status IN ('ok', 'partial') THEN 1 ELSE 0 END), 0) AS parsed,
               COALESCE(SUM(CASE WHEN parse_status = 'failed' THEN 1 ELSE 0 END), 0) AS failed,
               COALESCE(SUM(CASE WHEN parse_status = 'skipped' THEN 1 ELSE 0 END), 0) AS skipped
        FROM files WHERE repo_id = ?
        """,
        (repo_id,),
    ).fetchone()

    symbol_total = connection.execute(
        "SELECT COUNT(*) AS count FROM symbols WHERE repo_id = ?", (repo_id,)
    ).fetchone()
    import_total = connection.execute(
        "SELECT COUNT(*) AS count FROM edges WHERE repo_id = ? AND kind IN ('imports','re_exports')",
        (repo_id,),
    ).fetchone()

    by_kind = {
        row["kind"]: int(row["count"])
        for row in connection.execute(
            "SELECT kind, COUNT(*) AS count FROM symbols WHERE repo_id = ? GROUP BY kind",
            (repo_id,),
        )
    }
    by_language = {
        row["language"]: int(row["count"])
        for row in connection.execute(
            """
            SELECT language, COUNT(*) AS count FROM files
            WHERE repo_id = ? AND language IS NOT NULL
            GROUP BY language
            """,
            (repo_id,),
        )
    }
    by_status = {
        row["status"]: int(row["count"])
        for row in connection.execute(
            """
            SELECT status, COUNT(*) AS count FROM edges
            WHERE repo_id = ? AND kind IN ('imports','re_exports')
            GROUP BY status
            """,
            (repo_id,),
        )
    }

    parse_errors = [
        {
            "path": row["rel_path"],
            "status": row["parse_status"],
            "error": row["parse_error"],
        }
        for row in connection.execute(
            """
            SELECT rel_path, parse_status, parse_error
            FROM files
            WHERE repo_id = ? AND parse_error IS NOT NULL
            ORDER BY rel_path COLLATE NOCASE
            LIMIT 100
            """,
            (repo_id,),
        )
    ]

    return {
        "repo_id": repo_id,
        "statistics": {
            "files_total": int(file_counts["total"]),
            "files_supported": int(file_counts["supported"]),
            "files_parsed": int(file_counts["parsed"]),
            "files_failed": int(file_counts["failed"]),
            "files_skipped": int(file_counts["skipped"]),
            "symbols": int(symbol_total["count"]),
            "imports": int(import_total["count"]),
            "dependencies": by_status,
            "by_kind": by_kind,
            "by_language": by_language,
        },
        "parse_errors": parse_errors,
        "run": latest_scan(connection, repo_id),
    }
