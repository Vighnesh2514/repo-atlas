"""Parse phase of the indexing pipeline.

Runs after the structural scan, streams stored files in bounded pages, and
persists symbols, import declarations and resolved dependencies. A single bad
file is recorded and skipped; it never aborts the repository run.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from app.analysis.resolver import ImportResolver, Resolution
from app.core.config import Settings
from app.core.errors import AppError
from app.core.paths import resolve_within_root
from app.indexer.chunks import hash_source, index_code_chunks
from app.parsers.base import ParsedImport, ParsedSymbol
from app.parsers.engine import parse_source

logger = logging.getLogger(__name__)

PAGE_SIZE = 200
MAX_SYMBOLS_PER_FILE = 5_000
MAX_IMPORTS_PER_FILE = 2_000
MAX_PARSE_FILE_BYTES = 1_048_576


@dataclass(slots=True)
class IntelligenceStats:
    files_parsed: int = 0
    files_failed: int = 0
    files_skipped: int = 0
    symbols: int = 0
    imports: int = 0
    dependencies_resolved: int = 0
    chunks: int = 0

    @property
    def files_processed(self) -> int:
        return self.files_parsed + self.files_failed


def run_intelligence(
    connection: sqlite3.Connection,
    repo_id: int,
    root: Path,
    run_id: int,
    settings: Settings,
) -> IntelligenceStats:
    files = {
        row["rel_path"]: int(row["id"])
        for row in connection.execute(
            "SELECT id, rel_path FROM files WHERE repo_id = ?", (repo_id,)
        )
    }
    resolver = ImportResolver(root, files)
    stats = IntelligenceStats()
    last_id = 0
    limit = min(settings.max_file_bytes, MAX_PARSE_FILE_BYTES)

    while True:
        rows = connection.execute(
            """
            SELECT id, rel_path, language, size_bytes
            FROM files
            WHERE repo_id = ? AND language IS NOT NULL AND skip_reason IS NULL AND id > ?
            ORDER BY id
            LIMIT ?
            """,
            (repo_id, last_id, PAGE_SIZE),
        ).fetchall()
        if not rows:
            break

        for row in rows:
            try:
                connection.execute("SAVEPOINT file_parse")
                _parse_file(
                    connection,
                    repo_id=repo_id,
                    root=root,
                    row=row,
                    files=files,
                    resolver=resolver,
                    stats=stats,
                    max_bytes=limit,
                )
                connection.execute("RELEASE file_parse")
            except Exception as exc:
                connection.execute("ROLLBACK TO file_parse")
                connection.execute("RELEASE file_parse")
                logger.error(
                    "file_parse_failed",
                    extra={
                        "event": "file_parse_failed",
                        "repo_id": repo_id,
                        "path": row["rel_path"],
                        "error_type": type(exc).__name__,
                    },
                )
                _mark_file(
                    connection,
                    int(row["id"]),
                    "failed",
                    "Internal parse error; see server logs.",
                    0,
                    0,
                    0,
                )
                stats.files_failed += 1

        last_id = int(rows[-1]["id"])
        connection.commit()
        _write_run_progress(connection, run_id, stats)
        connection.commit()

    return stats


def _parse_file(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    root: Path,
    row: sqlite3.Row,
    files: dict[str, int],
    resolver: ImportResolver,
    stats: IntelligenceStats,
    max_bytes: int,
) -> None:
    file_id = int(row["id"])
    rel_path = str(row["rel_path"])
    language = str(row["language"])
    started = time.perf_counter()

    try:
        source = _read_source(root, rel_path, max_bytes)
    except AppError as exc:
        _mark_file(connection, file_id, "failed", exc.message, 0, 0, 0)
        stats.files_failed += 1
        return
    except OSError:
        _mark_file(connection, file_id, "failed", "File could not be read.", 0, 0, 0)
        stats.files_failed += 1
        return

    result = parse_source(language, source)
    duration_ms = int((time.perf_counter() - started) * 1000)
    digest = hash_source(source)
    stats.chunks += index_code_chunks(
        connection, repo_id=repo_id, file_id=file_id, source=source
    )
    if result.error is not None:
        _mark_file(
            connection,
            file_id,
            "failed",
            result.error,
            0,
            0,
            duration_ms,
            content_hash=digest,
        )
        stats.files_failed += 1
        return

    notes: list[str] = []
    symbols = result.symbols
    imports = result.imports
    if len(symbols) > MAX_SYMBOLS_PER_FILE:
        symbols = symbols[:MAX_SYMBOLS_PER_FILE]
        notes.append(f"Symbol limit reached ({MAX_SYMBOLS_PER_FILE}).")
    if len(imports) > MAX_IMPORTS_PER_FILE:
        imports = imports[:MAX_IMPORTS_PER_FILE]
        notes.append(f"Import limit reached ({MAX_IMPORTS_PER_FILE}).")

    inserted_symbols = _insert_symbols(
        connection,
        repo_id=repo_id,
        file_id=file_id,
        language=language,
        symbols=symbols,
    )
    inserted_imports, resolved = _insert_imports(
        connection,
        repo_id=repo_id,
        file_id=file_id,
        rel_path=rel_path,
        language=language,
        imports=imports,
        files=files,
        resolver=resolver,
    )

    stats.files_parsed += 1
    stats.symbols += inserted_symbols
    stats.imports += inserted_imports
    stats.dependencies_resolved += resolved

    if result.has_syntax_errors:
        notes.insert(0, "Syntax errors in file; extraction is partial.")
    status = "partial" if notes else "ok"
    _mark_file(
        connection,
        file_id,
        status,
        " ".join(notes) if notes else None,
        inserted_symbols,
        inserted_imports,
        duration_ms,
        content_hash=digest,
    )


def _read_source(root: Path, rel_path: str, max_bytes: int) -> bytes:
    path = resolve_within_root(root, tuple(rel_path.split("/")))
    if not path.is_file():
        raise AppError(
            "File no longer exists on disk.",
            code="file_not_found",
            status_code=404,
        )
    size = path.stat().st_size
    if size > max_bytes:
        raise AppError(
            f"File exceeds the parse limit of {max_bytes} bytes.",
            code="file_too_large",
            status_code=413,
        )
    with path.open("rb") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise AppError(
            f"File exceeds the parse limit of {max_bytes} bytes.",
            code="file_too_large",
            status_code=413,
        )
    return data


def _insert_symbols(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    file_id: int,
    language: str,
    symbols: list[ParsedSymbol],
) -> int:
    ids: list[int | None] = []
    inserted = 0

    for symbol in symbols:
        parent_id = None
        if symbol.parent_index is not None and 0 <= symbol.parent_index < len(ids):
            parent_id = ids[symbol.parent_index]

        connection.execute(
            """
            INSERT OR IGNORE INTO symbols (
                repo_id, file_id, parent_symbol_id, name, qualname, kind,
                start_line, start_col, end_line, end_col, signature,
                is_exported, doc, visibility, parameters_json, language
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                repo_id,
                file_id,
                parent_id,
                symbol.name,
                symbol.qualname,
                symbol.kind,
                symbol.start_line,
                symbol.start_col,
                symbol.end_line,
                symbol.end_col,
                symbol.signature,
                1 if symbol.is_exported else 0,
                symbol.doc,
                symbol.visibility,
                json.dumps(list(symbol.parameters)),
                language,
            ),
        )
        row = connection.execute(
            "SELECT id FROM symbols WHERE file_id = ? AND qualname = ? AND start_line = ?",
            (file_id, symbol.qualname, symbol.start_line),
        ).fetchone()
        ids.append(int(row["id"]) if row is not None else None)
        inserted += 1

    return inserted


def _insert_imports(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    file_id: int,
    rel_path: str,
    language: str,
    imports: list[ParsedImport],
    files: dict[str, int],
    resolver: ImportResolver,
) -> tuple[int, int]:
    resolved_count = 0
    rows: list[tuple[object, ...]] = []

    for declaration in imports:
        resolution: Resolution = resolver.resolve(
            rel_path, declaration.module, language, declaration.imported_name
        )
        target_file_id = None
        if resolution.status == "resolved" and resolution.target_path is not None:
            target_file_id = files.get(resolution.target_path)
            if target_file_id is None:
                resolution = Resolution(
                    status="unresolved",
                    target_path=None,
                    confidence="estimated",
                    method="unknown",
                    reason="Resolved target is not part of the repository index.",
                )
            else:
                resolved_count += 1

        target_kind = {
            "resolved": "file",
            "external": "package",
        }.get(resolution.status, "unresolved")

        rows.append(
            (
                repo_id,
                file_id,
                target_file_id,
                declaration.kind,
                declaration.module,
                target_kind,
                resolution.confidence,
                resolution.method,
                resolution.reason,
                declaration.line,
                declaration.col,
                resolution.status,
                declaration.import_type,
                declaration.imported_name,
                declaration.alias,
                1 if declaration.is_type_only else 0,
            )
        )

    if rows:
        connection.executemany(
            """
            INSERT INTO edges (
                repo_id, src_file_id, dst_file_id, kind, target_specifier,
                target_kind, confidence, resolution, reason, line, col,
                status, import_type, imported_name, alias, is_type_only
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    return len(rows), resolved_count


def _mark_file(
    connection: sqlite3.Connection,
    file_id: int,
    status: str,
    error: str | None,
    symbols: int,
    imports: int,
    duration_ms: int,
    *,
    content_hash: str | None = None,
) -> None:
    connection.execute(
        """
        UPDATE files
        SET parse_status = ?, parse_error = ?, symbol_count = ?, import_count = ?,
            parse_duration_ms = ?, content_hash = COALESCE(?, content_hash)
        WHERE id = ?
        """,
        (status, error, symbols, imports, duration_ms, content_hash, file_id),
    )


def _write_run_progress(
    connection: sqlite3.Connection, run_id: int, stats: IntelligenceStats
) -> None:
    connection.execute(
        """
        UPDATE index_runs
        SET files_parsed = ?, files_parse_failed = ?, symbols_extracted = ?,
            imports_extracted = ?, dependencies_resolved = ?
        WHERE id = ?
        """,
        (
            stats.files_parsed,
            stats.files_failed,
            stats.symbols,
            stats.imports,
            stats.dependencies_resolved,
            run_id,
        ),
    )
