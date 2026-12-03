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
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.analysis.resolver import ImportResolver, Resolution
from app.core.config import Settings
from app.core.errors import AppError
from app.core.paths import canonical_relative_path, resolve_within_root
from app.indexer.chunks import hash_source, index_code_chunks
from app.indexer.staging import ensure_path_reference_table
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


@dataclass(frozen=True, slots=True)
class _EdgeDraft:
    """One import edge before its destination is written.

    ``target_path`` is set only when the target is part of the repository index.
    """

    repo_id: int
    src_file_id: int
    src_path: str
    target_path: str | None
    kind: str
    target_specifier: str
    target_kind: str
    confidence: str
    resolution: str
    reason: str | None
    line: int
    col: int
    status: str
    import_type: str
    imported_name: str | None
    alias: str | None
    is_type_only: int


_EDGE_INSERT_SQL = """
    INSERT INTO edges (
        repo_id, src_file_id, dst_file_id, kind, target_specifier,
        target_kind, confidence, resolution, reason, line, col,
        status, import_type, imported_name, alias, is_type_only
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def _edge_values(edge: _EdgeDraft, dst_file_id: int | None) -> tuple[object, ...]:
    return (
        edge.repo_id,
        edge.src_file_id,
        dst_file_id,
        edge.kind,
        edge.target_specifier,
        edge.target_kind,
        edge.confidence,
        edge.resolution,
        edge.reason,
        edge.line,
        edge.col,
        edge.status,
        edge.import_type,
        edge.imported_name,
        edge.alias,
        edge.is_type_only,
    )


class ImportTargets(Protocol):
    """Where import edges point, in the database that is being written."""

    def contains(self, path: str) -> bool: ...

    def resolver_paths(self) -> Sequence[str]: ...

    def store(self, connection: sqlite3.Connection, edges: list[_EdgeDraft]) -> None: ...


class IdImportTargets:
    """Targets addressed by ``files.id`` in the same database. Production path.

    The ids are used only for writing ``dst_file_id``. Resolution sees the paths,
    in the order the mapping was built.
    """

    def __init__(self, files: Mapping[str, int]) -> None:
        self._files = files

    def contains(self, path: str) -> bool:
        return path in self._files

    def resolver_paths(self) -> Sequence[str]:
        return tuple(self._files)

    def store(self, connection: sqlite3.Connection, edges: list[_EdgeDraft]) -> None:
        if not edges:
            return
        connection.executemany(
            _EDGE_INSERT_SQL,
            [
                _edge_values(
                    edge,
                    self._files[edge.target_path] if edge.target_path is not None else None,
                )
                for edge in edges
            ],
        )


class PathImportTargets:
    """Targets addressed by canonical repository-relative path. Staging databases.

    The known paths are the repository's complete final file set, not only the
    files written to the staging database. Each stored edge keeps its source and
    target paths in ``staged_edge_reference`` so publication can map them to
    main-database ids later.
    """

    def __init__(self, known_paths: Iterable[str]) -> None:
        canonical = tuple(canonical_relative_path(path) for path in known_paths)
        self._ordered = canonical
        self._paths = frozenset(canonical)
        self._reference_table_ready = False
        if len(self._paths) != len(canonical):
            raise ValueError("Repository paths are not unique after normalisation.")

    def contains(self, path: str) -> bool:
        return path in self._paths

    def resolver_paths(self) -> Sequence[str]:
        return self._ordered

    def store(self, connection: sqlite3.Connection, edges: list[_EdgeDraft]) -> None:
        if not edges:
            return
        if not self._reference_table_ready:
            # One DDL per scan targets object, not per importer. The same
            # staging connection is used for the life of the object.
            ensure_path_reference_table(connection)
            self._reference_table_ready = True
        for edge in edges:
            cursor = connection.execute(_EDGE_INSERT_SQL, _edge_values(edge, None))
            connection.execute(
                "INSERT INTO staged_edge_reference (edge_id, src_path, target_path) VALUES (?, ?, ?)",
                (int(cursor.lastrowid), edge.src_path, edge.target_path),
            )


def run_intelligence(
    connection: sqlite3.Connection,
    repo_id: int,
    root: Path,
    run_id: int,
    settings: Settings,
    file_ids: frozenset[int] | None = None,
    *,
    targets: ImportTargets | None = None,
    cancel_check: Callable[[], None] | None = None,
    progress_callback: Callable[[IntelligenceStats], None] | None = None,
    collect_calls: bool = False,
) -> IntelligenceStats:
    """Parse staged files and persist symbols, imports and chunks.

    ``cancel_check`` is optional so existing callers are unchanged. When given,
    it is called only at safe boundaries between files and pages; it must raise
    to abort. A cancellation is never swallowed by the per-file error handler.
    """
    if targets is None:
        targets = IdImportTargets(
            {
                row["rel_path"]: int(row["id"])
                for row in connection.execute(
                    "SELECT id, rel_path FROM files WHERE repo_id = ?", (repo_id,)
                )
            }
        )
    else:
        staged = [
            row["rel_path"]
            for row in connection.execute(
                "SELECT rel_path FROM files WHERE repo_id = ?", (repo_id,)
            )
        ]
        unknown = [path for path in staged if not targets.contains(path)]
        if unknown:
            raise ValueError(
                f"{len(unknown)} staged file(s) are not in the repository path index."
            )
    if collect_calls:
        from app.indexer.calls import ensure_call_tables

        ensure_call_tables(connection)
    resolver = ImportResolver(root, targets.resolver_paths())
    stats = IntelligenceStats()
    last_id = 0
    limit = min(settings.max_file_bytes, MAX_PARSE_FILE_BYTES)

    while True:
        if cancel_check is not None:
            cancel_check()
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
            if file_ids is not None and int(row["id"]) not in file_ids:
                continue
            # Outside the per-file try: cancellation must abort the scan, not be
            # recorded as a parse failure.
            if cancel_check is not None:
                cancel_check()
            try:
                connection.execute("SAVEPOINT file_parse")
                _parse_file(
                    connection,
                    repo_id=repo_id,
                    root=root,
                    row=row,
                    targets=targets,
                    resolver=resolver,
                    stats=stats,
                    max_bytes=limit,
                    collect_calls=collect_calls,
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

        if cancel_check is not None:
            cancel_check()
        if progress_callback is not None:
            # Operational telemetry only; never written to the database.
            progress_callback(stats)
        last_id = int(rows[-1]["id"])
        connection.commit()

    return stats


def _parse_file(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    root: Path,
    row: sqlite3.Row,
    targets: ImportTargets,
    resolver: ImportResolver,
    stats: IntelligenceStats,
    max_bytes: int,
    collect_calls: bool = False,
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
    if collect_calls:
        from app.indexer.calls import record_call_sites

        record_call_sites(
            connection,
            repo_id=repo_id,
            rel_path=rel_path,
            symbols=symbols,
            calls=result.calls,
        )
    inserted_imports, resolved = _insert_imports(
        connection,
        repo_id=repo_id,
        file_id=file_id,
        rel_path=rel_path,
        language=language,
        imports=imports,
        targets=targets,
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


def insert_import_edges(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    file_id: int,
    rel_path: str,
    language: str,
    imports: list[ParsedImport],
    resolver: ImportResolver,
    files: Mapping[str, int] | None = None,
    targets: ImportTargets | None = None,
) -> None:
    """Resolve and store import declarations for a file without parsing it again.

    Pass either ``files`` (ids in this database) or ``targets``.
    """
    if targets is None:
        if files is None:
            raise ValueError("insert_import_edges needs files or targets.")
        targets = IdImportTargets(files)
    _insert_imports(
        connection,
        repo_id=repo_id,
        file_id=file_id,
        rel_path=rel_path,
        language=language,
        imports=imports,
        targets=targets,
        resolver=resolver,
    )


def _insert_imports(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    file_id: int,
    rel_path: str,
    language: str,
    imports: list[ParsedImport],
    targets: ImportTargets,
    resolver: ImportResolver,
) -> tuple[int, int]:
    resolved_count = 0
    drafts: list[_EdgeDraft] = []

    for declaration in imports:
        resolution: Resolution = resolver.resolve(
            rel_path, declaration.module, language, declaration.imported_name
        )
        target_path: str | None = None
        if resolution.status == "resolved" and resolution.target_path is not None:
            if targets.contains(resolution.target_path):
                target_path = resolution.target_path
                resolved_count += 1
            else:
                resolution = Resolution(
                    status="unresolved",
                    target_path=None,
                    confidence="estimated",
                    method="unknown",
                    reason="Resolved target is not part of the repository index.",
                )

        target_kind = {
            "resolved": "file",
            "external": "package",
        }.get(resolution.status, "unresolved")

        drafts.append(
            _EdgeDraft(
                repo_id=repo_id,
                src_file_id=file_id,
                src_path=rel_path,
                target_path=target_path,
                kind=declaration.kind,
                target_specifier=declaration.module,
                target_kind=target_kind,
                confidence=resolution.confidence,
                resolution=resolution.method,
                reason=resolution.reason,
                line=declaration.line,
                col=declaration.col,
                status=resolution.status,
                import_type=declaration.import_type,
                imported_name=declaration.imported_name,
                alias=declaration.alias,
                is_type_only=1 if declaration.is_type_only else 0,
            )
        )

    targets.store(connection, drafts)
    return len(drafts), resolved_count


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
