"""Repository-scoped source retrieval: filename, path, symbol and code search.

Search uses existing indexed data only:

* filenames/paths → ``files`` (indexed)
* symbols → the Phase 3 AST symbol table (no duplicate index)
* code text → Phase 0 ``code_chunks`` + FTS5, populated during parsing

Snippets are read back through a validated, repository-contained source reader.
Nothing here performs network access or invents paths.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.errors import AppError
from app.core.paths import (
    normalize_relative_path,
    relative_to_posix,
    resolve_within_root,
)
from app.core.security import contains_secret_patterns
from app.indexer.chunks import decode_source
from app.indexer.filters import looks_binary
from app.services.repos import get_file_row, get_repository_row

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 50
MAX_ALL_RESULTS = 200
ALL_FETCH_PER_TYPE = 200
SNIPPET_LINES = 12
MAX_SNIPPET_CHARS = 1_600
MAX_EVIDENCE_LINES = 500

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_SEARCH_TYPES = {"auto", "all", "filename", "path", "symbol", "code"}


@dataclass(frozen=True, slots=True)
class SearchFilters:
    language: str | None = None
    directory: str = ""


@dataclass(slots=True)
class SearchHit:
    match_type: str
    result_id: str
    file_id: int
    rel_path: str
    name: str
    language: str | None
    size_bytes: int
    mtime_ns: int
    start_line: int
    end_line: int
    score: float
    ranking: str
    symbol_id: int | None = None
    symbol_name: str | None = None
    symbol_qualname: str | None = None
    symbol_kind: str | None = None
    chunk_text: str | None = None
    chunk_id: int | None = None
    chunk_hash: str | None = None
    content_hash: str | None = None


@dataclass(slots=True)
class SourceRange:
    lines: list[str]
    line_count: int
    start_line: int
    end_line: int
    total_bytes: int
    truncated: bool
    sensitive: bool
    current_size_bytes: int
    current_mtime_ns: int


def normalize_filters(language: str | None, directory: str | None) -> SearchFilters:
    value = (directory or "").strip()
    if value == ".":
        normalized_directory = "."
    elif value in {"", "/"}:
        normalized_directory = ""
    else:
        normalized_directory = relative_to_posix(
            normalize_relative_path(value, allow_empty=True)
        )

    normalized_language = language.strip().lower() if language and language.strip() else None
    return SearchFilters(language=normalized_language, directory=normalized_directory)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filter_sql(filters: SearchFilters) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if filters.language:
        if filters.language == "unknown":
            clauses.append("f.language IS NULL")
        else:
            clauses.append("f.language = ? COLLATE NOCASE")
            params.append(filters.language)

    if filters.directory == ".":
        clauses.append("instr(f.rel_path, '/') = 0")
    elif filters.directory:
        clauses.append("(f.rel_path = ? OR f.rel_path LIKE ? ESCAPE '\\')")
        params.extend(
            [filters.directory, f"{_escape_like(filters.directory)}/%"]
        )

    return (" AND ".join(clauses), params)


def query_tokens(query: str) -> list[str]:
    """Normalise a question/query into lowercase alphanumeric terms."""
    return [token.casefold() for token in _TOKEN_RE.findall(query)]


def _fts_query(query: str) -> str | None:
    tokens = _TOKEN_RE.findall(query)
    if not tokens:
        return None
    stripped = query.strip()
    if stripped.startswith('"') and stripped.endswith('"') and len(stripped) > 2:
        return '"' + " ".join(tokens) + '"'
    # Quoting each token prevents FTS5 keywords (AND/OR/NOT/NEAR) from being
    # interpreted as operators, and keeps the query parameterised and safe.
    return " AND ".join(f'"{token}"*' for token in tokens)


# --------------------------------------------------------------------- search


def search_repository(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    query: str,
    search_type: str,
    language: str | None,
    directory: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    repository = get_repository_row(connection, repo_id)
    root = Path(repository["root_path"])
    filters = normalize_filters(language, directory)

    if search_type not in _SEARCH_TYPES:
        raise AppError("Unknown search type.", code="invalid_search_type", status_code=400)

    page_size = max(1, min(page_size, MAX_PAGE_SIZE))
    page = max(1, page)
    offset = (page - 1) * page_size

    if search_type == "all":
        hits, exact, limited = _search_all(connection, repo_id, query, filters)
        total = len(hits)
        page_hits = hits[offset : offset + page_size]
        total_is_exact = exact
    elif search_type == "auto":
        hits, total = _auto_hits(
            connection, repo_id, query, filters, page_size, offset
        )
        page_hits = hits
        total_is_exact = True
        limited = False
    else:
        getter = {
            "filename": _filename_hits,
            "path": _path_hits,
            "symbol": _symbol_hits,
            "code": _code_hits,
        }[search_type]
        hits, total = getter(connection, repo_id, query, filters, page_size, offset)
        page_hits = hits
        total_is_exact = True
        limited = False

    results = [_materialize(hit, root, settings, repo_id) for hit in page_hits]

    return {
        "repo_id": repo_id,
        "generation": int(repository["index_generation"]),
        "query": query,
        "type": search_type,
        "filters": {
            "language": filters.language,
            "directory": filters.directory,
        },
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_is_exact": total_is_exact,
        "limited": limited,
        "has_more": offset + len(results) < total,
        "results": results,
    }


def collect_search_hits(
    connection: sqlite3.Connection,
    repo_id: int,
    *,
    query: str,
    search_type: str,
    language: str | None,
    directory: str | None,
    limit: int,
) -> tuple[list[SearchHit], bool]:
    """Return ranked hits for context building without materialising snippets.

    This is the same retrieval path as the public search endpoint, so context
    assembly never invents a second search implementation. ``limited`` is true
    when the requested mode had more matching rows than were fetched.
    """
    if search_type not in _SEARCH_TYPES:
        raise AppError("Unknown search type.", code="invalid_search_type", status_code=400)

    filters = normalize_filters(language, directory)
    limit = max(1, min(limit, MAX_ALL_RESULTS))

    if search_type == "all":
        hits, exact, limited = _search_all(connection, repo_id, query, filters)
        if len(hits) > limit:
            return hits[:limit], True
        return hits, limited or not exact

    if search_type == "auto":
        hits, total = _auto_hits(connection, repo_id, query, filters, limit, 0)
        return hits, total > limit

    getter = {
        "filename": _filename_hits,
        "path": _path_hits,
        "symbol": _symbol_hits,
        "code": _code_hits,
    }[search_type]
    hits, total = getter(connection, repo_id, query, filters, limit, 0)
    return hits, total > limit


def _search_all(
    connection: sqlite3.Connection,
    repo_id: int,
    query: str,
    filters: SearchFilters,
) -> tuple[list[SearchHit], bool, bool]:
    collected: list[SearchHit] = []
    exact = True
    limited = False

    for getter in (_filename_hits, _path_hits, _symbol_hits, _code_hits):
        hits, total = getter(
            connection, repo_id, query, filters, ALL_FETCH_PER_TYPE, 0
        )
        collected.extend(hits)
        if total > ALL_FETCH_PER_TYPE:
            exact = False
            limited = True

    deduped: dict[str, SearchHit] = {}
    for hit in collected:
        deduped.setdefault(hit.result_id, hit)

    ordered = sorted(
        deduped.values(),
        key=lambda hit: (
            -hit.score,
            hit.match_type,
            hit.rel_path,
            hit.start_line,
            hit.result_id,
        ),
    )
    if len(ordered) > MAX_ALL_RESULTS:
        ordered = ordered[:MAX_ALL_RESULTS]
        limited = True
        exact = False
    return ordered, exact, limited


# ----------------------------------------------------------- type-specific


def _auto_hits(
    connection: sqlite3.Connection,
    repo_id: int,
    query: str,
    filters: SearchFilters,
    limit: int,
    offset: int,
) -> tuple[list[SearchHit], int]:
    """Legacy-compatible default: filename OR path, one hit per file.

    Phase 2's file search combined name and path matches with ``limit``. Keeping
    that behaviour as the default preserves the existing explorer while the
    richer modes stay opt-in through ``type``.
    """
    filename_hits, _ = _filename_hits(
        connection, repo_id, query, filters, ALL_FETCH_PER_TYPE, 0
    )
    path_hits, _ = _path_hits(
        connection, repo_id, query, filters, ALL_FETCH_PER_TYPE, 0
    )

    merged: dict[int, SearchHit] = {}
    for hit in filename_hits:
        merged[hit.file_id] = hit
    for hit in path_hits:
        merged.setdefault(hit.file_id, hit)

    ordered = sorted(
        merged.values(),
        key=lambda hit: (len(hit.rel_path), hit.rel_path.casefold(), hit.file_id),
    )
    return ordered[offset : offset + limit], len(ordered)


def _filename_hits(
    connection: sqlite3.Connection,
    repo_id: int,
    query: str,
    filters: SearchFilters,
    limit: int,
    offset: int,
) -> tuple[list[SearchHit], int]:
    escaped = _escape_like(query)
    exact = query
    prefix = f"{escaped}%"
    contains = f"%{escaped}%"
    filter_sql, filter_params = _filter_sql(filters)
    where = f"f.repo_id = ? AND f.name LIKE ? ESCAPE '\\'"
    if filter_sql:
        where = f"{where} AND {filter_sql}"

    total = int(
        connection.execute(
            f"SELECT COUNT(*) FROM files f WHERE {where}",
            [repo_id, contains, *filter_params],
        ).fetchone()[0]
    )

    rows = connection.execute(
        f"""
        SELECT f.id, f.rel_path, f.name, f.language, f.size_bytes, f.mtime_ns,
               f.content_hash,
               CASE WHEN f.name = ? COLLATE NOCASE THEN 0
                    WHEN f.name LIKE ? ESCAPE '\\' THEN 1
                    ELSE 2 END AS rank
        FROM files f
        WHERE {where}
        ORDER BY rank, length(f.name), f.rel_path COLLATE NOCASE, f.id
        LIMIT ? OFFSET ?
        """,
        [exact, prefix, repo_id, contains, *filter_params, limit, offset],
    ).fetchall()

    hits = []
    for row in rows:
        rank = int(row["rank"])
        hits.append(
            SearchHit(
                match_type="filename",
                result_id=f"file:{row['id']}:name",
                file_id=int(row["id"]),
                rel_path=row["rel_path"],
                name=row["name"],
                language=row["language"],
                size_bytes=int(row["size_bytes"]),
                mtime_ns=int(row["mtime_ns"]),
                start_line=1,
                end_line=SNIPPET_LINES,
                score={0: 1.0, 1: 0.9, 2: 0.8}[rank],
                ranking={
                    0: "Exact filename match",
                    1: "Filename starts with query",
                    2: "Filename contains query",
                }[rank],
                content_hash=row["content_hash"],
            )
        )
    return hits, total


def _path_hits(
    connection: sqlite3.Connection,
    repo_id: int,
    query: str,
    filters: SearchFilters,
    limit: int,
    offset: int,
) -> tuple[list[SearchHit], int]:
    escaped = _escape_like(query)
    exact = query
    prefix = f"{escaped}%"
    contains = f"%{escaped}%"
    filter_sql, filter_params = _filter_sql(filters)
    where = f"f.repo_id = ? AND f.rel_path LIKE ? ESCAPE '\\'"
    if filter_sql:
        where = f"{where} AND {filter_sql}"

    total = int(
        connection.execute(
            f"SELECT COUNT(*) FROM files f WHERE {where}",
            [repo_id, contains, *filter_params],
        ).fetchone()[0]
    )

    rows = connection.execute(
        f"""
        SELECT f.id, f.rel_path, f.name, f.language, f.size_bytes, f.mtime_ns,
               f.content_hash,
               CASE WHEN f.rel_path = ? COLLATE NOCASE THEN 0
                    WHEN f.rel_path LIKE ? ESCAPE '\\' THEN 1
                    ELSE 2 END AS rank
        FROM files f
        WHERE {where}
        ORDER BY rank, length(f.rel_path), f.rel_path COLLATE NOCASE, f.id
        LIMIT ? OFFSET ?
        """,
        [exact, prefix, repo_id, contains, *filter_params, limit, offset],
    ).fetchall()

    hits = []
    for row in rows:
        rank = int(row["rank"])
        hits.append(
            SearchHit(
                match_type="path",
                result_id=f"file:{row['id']}:path",
                file_id=int(row["id"]),
                rel_path=row["rel_path"],
                name=row["name"],
                language=row["language"],
                size_bytes=int(row["size_bytes"]),
                mtime_ns=int(row["mtime_ns"]),
                start_line=1,
                end_line=SNIPPET_LINES,
                score={0: 0.75, 1: 0.7, 2: 0.6}[rank],
                ranking={
                    0: "Exact path match",
                    1: "Path starts with query",
                    2: "Path contains query",
                }[rank],
                content_hash=row["content_hash"],
            )
        )
    return hits, total


def _symbol_hits(
    connection: sqlite3.Connection,
    repo_id: int,
    query: str,
    filters: SearchFilters,
    limit: int,
    offset: int,
) -> tuple[list[SearchHit], int]:
    escaped = _escape_like(query)
    exact = query
    prefix = f"{escaped}%"
    contains = f"%{escaped}%"
    filter_sql, filter_params = _filter_sql(filters)
    where = (
        "s.repo_id = ? AND (s.name LIKE ? ESCAPE '\\' OR s.qualname LIKE ? ESCAPE '\\')"
    )
    if filter_sql:
        where = f"{where} AND {filter_sql}"

    total = int(
        connection.execute(
            f"""
            SELECT COUNT(*) FROM symbols s JOIN files f ON f.id = s.file_id
            WHERE {where}
            """,
            [repo_id, contains, contains, *filter_params],
        ).fetchone()[0]
    )

    rows = connection.execute(
        f"""
        SELECT s.id, s.file_id, s.name, s.qualname, s.kind, s.start_line, s.end_line,
               f.rel_path, f.name AS file_name, f.language, f.size_bytes, f.mtime_ns,
               f.content_hash,
               CASE WHEN s.name = ? COLLATE NOCASE THEN 0
                    WHEN s.name LIKE ? ESCAPE '\\' THEN 1
                    WHEN s.qualname LIKE ? ESCAPE '\\' THEN 2
                    ELSE 3 END AS rank
        FROM symbols s
        JOIN files f ON f.id = s.file_id
        WHERE {where}
        ORDER BY rank, length(s.name), f.rel_path COLLATE NOCASE, s.start_line, s.id
        LIMIT ? OFFSET ?
        """,
        [
            exact,
            prefix,
            prefix,
            repo_id,
            contains,
            contains,
            *filter_params,
            limit,
            offset,
        ],
    ).fetchall()

    hits = []
    for row in rows:
        rank = int(row["rank"])
        start = int(row["start_line"])
        end = int(row["end_line"])
        hits.append(
            SearchHit(
                match_type="symbol",
                result_id=f"symbol:{row['id']}",
                file_id=int(row["file_id"]),
                rel_path=row["rel_path"],
                name=row["file_name"],
                language=row["language"],
                size_bytes=int(row["size_bytes"]),
                mtime_ns=int(row["mtime_ns"]),
                start_line=start,
                end_line=end,
                score={0: 0.95, 1: 0.85, 2: 0.75, 3: 0.65}[rank],
                ranking={
                    0: "Exact symbol name match",
                    1: "Symbol name starts with query",
                    2: "Qualified symbol name starts with query",
                    3: "Symbol name or qualified name contains query",
                }[rank],
                symbol_id=int(row["id"]),
                symbol_name=row["name"],
                symbol_qualname=row["qualname"],
                symbol_kind=row["kind"],
                content_hash=row["content_hash"],
            )
        )
    return hits, total


def _code_hits(
    connection: sqlite3.Connection,
    repo_id: int,
    query: str,
    filters: SearchFilters,
    limit: int,
    offset: int,
) -> tuple[list[SearchHit], int]:
    fts = _fts_query(query)
    if fts is None:
        return [], 0

    filter_sql, filter_params = _filter_sql(filters)
    where = "code_chunks_fts MATCH ? AND c.repo_id = ?"
    if filter_sql:
        where = f"{where} AND {filter_sql}"

    total = int(
        connection.execute(
            f"""
            SELECT COUNT(*)
            FROM code_chunks_fts
            JOIN code_chunks c ON c.id = code_chunks_fts.rowid
            JOIN files f ON f.id = c.file_id
            WHERE {where}
            """,
            [fts, repo_id, *filter_params],
        ).fetchone()[0]
    )

    rows = connection.execute(
        f"""
        SELECT c.id AS chunk_id, c.file_id, c.start_line, c.end_line, c.text,
               c.chunk_hash,
               f.rel_path, f.name, f.language, f.size_bytes, f.mtime_ns,
               f.content_hash,
               bm25(code_chunks_fts) AS bm
        FROM code_chunks_fts
        JOIN code_chunks c ON c.id = code_chunks_fts.rowid
        JOIN files f ON f.id = c.file_id
        WHERE {where}
        ORDER BY bm, f.rel_path COLLATE NOCASE, c.start_line, c.id
        LIMIT ? OFFSET ?
        """,
        [fts, repo_id, *filter_params, limit, offset],
    ).fetchall()

    hits = []
    for row in rows:
        bm = float(row["bm"])
        hits.append(
            SearchHit(
                match_type="code",
                result_id=f"chunk:{row['chunk_id']}",
                file_id=int(row["file_id"]),
                rel_path=row["rel_path"],
                name=row["name"],
                language=row["language"],
                size_bytes=int(row["size_bytes"]),
                mtime_ns=int(row["mtime_ns"]),
                start_line=int(row["start_line"]),
                end_line=int(row["end_line"]),
                score=round(1.0 / (1.0 + abs(bm)), 6),
                ranking=f"SQLite FTS5 BM25 ({bm:.4f}; lower is better)",
                chunk_text=row["text"],
                chunk_id=int(row["chunk_id"]),
                chunk_hash=row["chunk_hash"],
                content_hash=row["content_hash"],
            )
        )
    return hits, total


# ------------------------------------------------------------- materialise


def _is_stale(root: Path, rel_path: str, size_bytes: int, mtime_ns: int) -> bool:
    try:
        resolved = resolve_within_root(root, tuple(rel_path.split("/")))
        stat = resolved.stat()
    except (AppError, OSError):
        return True
    return (
        not resolved.is_file()
        or stat.st_size != size_bytes
        or stat.st_mtime_ns != mtime_ns
    )


def _materialize(
    hit: SearchHit, root: Path, settings: Settings, repo_id: int
) -> dict[str, Any]:
    stale = _is_stale(root, hit.rel_path, hit.size_bytes, hit.mtime_ns)
    snippet = ""
    start_line = hit.start_line
    end_line = hit.end_line

    if hit.chunk_text is not None:
        snippet = hit.chunk_text[:MAX_SNIPPET_CHARS]
    elif not stale:
        try:
            source = read_source_range(
                root,
                hit.rel_path,
                settings,
                hit.start_line,
                min(hit.end_line, hit.start_line + 19),
            )
            if not source.sensitive:
                snippet = "\n".join(source.lines)[:MAX_SNIPPET_CHARS]
                start_line = source.start_line
                end_line = (
                    min(hit.end_line, source.line_count)
                    if source.line_count
                    else hit.end_line
                )
        except AppError:
            # Oversized, binary or otherwise unreadable files keep the metadata
            # result with an empty snippet; staleness was determined by stat.
            snippet = ""

    symbol = None
    if hit.symbol_id is not None:
        symbol = {
            "id": hit.symbol_id,
            "name": hit.symbol_name,
            "qualname": hit.symbol_qualname,
            "kind": hit.symbol_kind,
        }

    return {
        "id": hit.result_id,
        "repo_id": repo_id,
        "file_id": hit.file_id,
        "path": hit.rel_path,
        "name": hit.name,
        "language": hit.language,
        "size_bytes": hit.size_bytes,
        "match_type": hit.match_type,
        "symbol": symbol,
        "line": start_line,
        "start_line": start_line,
        "end_line": end_line,
        "snippet": snippet,
        "score": round(float(hit.score), 6),
        "ranking": hit.ranking,
        "stale": stale,
    }


# ---------------------------------------------------------------- evidence


def read_source_range(
    root: Path,
    rel_path: str,
    settings: Settings,
    start_line: int,
    end_line: int,
) -> SourceRange:
    resolved = resolve_within_root(root, tuple(rel_path.split("/")))
    if not resolved.is_file():
        raise AppError(
            "The file no longer exists on disk. Rescan the repository.",
            code="file_not_found",
            status_code=404,
        )

    max_bytes = settings.max_file_bytes
    try:
        stat = resolved.stat()
    except OSError as exc:
        raise AppError(
            "The file could not be read.", code="permission_denied", status_code=403
        ) from exc

    if stat.st_size > max_bytes:
        raise AppError(
            f"This file exceeds the {max_bytes} byte read limit.",
            code="file_too_large",
            status_code=413,
            details={"max_bytes": max_bytes, "size_bytes": stat.st_size},
        )

    try:
        with resolved.open("rb") as handle:
            raw = handle.read(max_bytes + 1)
    except PermissionError as exc:
        raise AppError(
            "Permission denied while reading the file.",
            code="permission_denied",
            status_code=403,
        ) from exc
    except OSError as exc:
        raise AppError(
            "The file could not be read.", code="file_not_found", status_code=404
        ) from exc

    if len(raw) > max_bytes:
        raise AppError(
            "This file exceeds the read limit.", code="file_too_large", status_code=413
        )

    if looks_binary(raw[:8192]):
        raise AppError(
            "Binary files are not displayed.", code="binary_file", status_code=415
        )

    text = decode_source(raw)
    lines = text.splitlines()
    total = len(lines)

    if start_line < 1 or end_line < start_line:
        raise AppError(
            "Invalid line range.", code="invalid_range", status_code=400
        )
    if total > 0 and start_line > total:
        raise AppError(
            "The requested start line is past the end of the file.",
            code="range_not_available",
            status_code=400,
            details={"line_count": total},
        )

    effective_end = min(end_line, total) if total else 0
    selected = lines[start_line - 1 : effective_end] if total else []
    joined = "\n".join(selected)
    sensitive = contains_secret_patterns(joined)

    return SourceRange(
        lines=[] if sensitive else selected,
        line_count=total,
        start_line=start_line,
        end_line=effective_end,
        total_bytes=len(raw),
        truncated=end_line > total,
        sensitive=sensitive,
        current_size_bytes=stat.st_size,
        current_mtime_ns=stat.st_mtime_ns,
    )


def get_evidence(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    path: str,
    start_line: int,
    end_line: int | None,
) -> dict[str, Any]:
    repository = get_repository_row(connection, repo_id)
    file_row = get_file_row(connection, repo_id, path)
    root = Path(repository["root_path"])

    requested_end = end_line if end_line is not None else start_line + 39
    if requested_end < start_line:
        raise AppError("Invalid line range.", code="invalid_range", status_code=400)
    if requested_end - start_line + 1 > MAX_EVIDENCE_LINES:
        raise AppError(
            f"Line range is limited to {MAX_EVIDENCE_LINES} lines.",
            code="invalid_range",
            status_code=400,
        )

    source = read_source_range(
        root, file_row["rel_path"], settings, start_line, requested_end
    )
    if source.sensitive:
        raise AppError(
            "This file range looks like it contains credentials and is not displayed.",
            code="sensitive_file",
            status_code=403,
        )

    stale = (
        source.current_size_bytes != int(file_row["size_bytes"])
        or source.current_mtime_ns != int(file_row["mtime_ns"])
    )

    return {
        "repo_id": repo_id,
        "generation": int(repository["index_generation"]),
        "file_id": int(file_row["id"]),
        "path": file_row["rel_path"],
        "name": file_row["name"],
        "language": file_row["language"],
        "size_bytes": source.total_bytes,
        "line_count": source.line_count,
        "start_line": source.start_line,
        "end_line": source.end_line,
        "truncated": source.truncated,
        "stale": stale,
        "current_size_bytes": source.current_size_bytes,
        "current_mtime_ns": source.current_mtime_ns,
        "lines": [
            {"number": number, "text": text}
            for number, text in enumerate(
                source.lines, start=source.start_line
            )
        ],
        "content": "\n".join(source.lines),
    }
