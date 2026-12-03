"""Runtime coverage import, source mapping, freshness and coverage-aware impact."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from app.analysis.coverage import CoverageError, ParsedCoverage, ParsedFile
from app.analysis.test_impact import get_test_catalog, impact_for_functions
from app.core.config import Settings
from app.core.errors import AppError
from app.git.changes import read_status
from app.git.repository import inspect_repository, require_exact_repository
from app.git.runner import GitRunner
from app.services.repos import get_repository_row

MAX_REPORT_WARNINGS = 200
MAX_FILE_LINES_RETURNED = 20_000
MAX_REPORT_FILES_RETURNED = 500
_SHA = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _CurrentFile:
    id: int
    path: str
    content_hash: str | None


@dataclass(frozen=True, slots=True)
class _FunctionRow:
    id: int
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int


def normalize_report_path(
    raw: str, root: Path, indexed_paths: set[str]
) -> tuple[str | None, str, str | None]:
    """Return ``(relative_path, display_label, warning)`` for a report path.

    Absolute paths are accepted only when they resolve inside the registered
    repository. Everything else is an unmatched label; no filesystem lookup is
    performed for unmatched entries.
    """
    if not raw or "\x00" in raw:
        return None, "<invalid>", "Ignored a coverage path with an invalid character."
    value = raw.strip().replace("\\", "/")
    if not value:
        return None, "<invalid>", "Ignored an empty coverage path."
    display = value
    if value.startswith("/") or re.match(r"^[A-Za-z]:/", value):
        root_abs = os.path.normcase(os.path.abspath(str(root)))
        candidate = os.path.normcase(os.path.abspath(value))
        try:
            inside = os.path.commonpath([root_abs, candidate]) == root_abs
        except ValueError:
            inside = False
        if not inside:
            label = f"<external>/{PurePosixPath(value).name}"
            return None, label, "Coverage path is outside the repository and was not read."
        value = os.path.relpath(candidate, root_abs).replace("\\", "/")
        display = value
    while value.startswith("./"):
        value = value[2:]
    pure = PurePosixPath(value)
    if pure.is_absolute() or ".." in pure.parts:
        return None, f"<invalid>/{pure.name}", "Coverage path traversal was rejected."
    normalized = str(pure)
    if normalized in indexed_paths:
        return normalized, normalized, None
    # A report may prefix the repository directory or an absolute source root
    # already stripped above. Match only a unique suffix of an indexed path.
    suffix_matches = [
        path
        for path in indexed_paths
        if normalized.endswith(f"/{path}")
    ]
    if len(suffix_matches) == 1:
        return suffix_matches[0], suffix_matches[0], None
    if len(suffix_matches) > 1:
        longest = max(len(path) for path in suffix_matches)
        best = [path for path in suffix_matches if len(path) == longest]
        if len(best) == 1:
            return best[0], best[0], None
        return None, display, "Coverage path matched multiple indexed files."
    return None, display, "Coverage path does not match an indexed file."


def current_revision(
    connection: sqlite3.Connection, repo_id: int, settings: Settings
) -> str | None:
    try:
        runner = GitRunner(settings)
        context = require_exact_repository(inspect_repository(connection, repo_id, runner))
        status, _ = read_status(connection, context, runner)
        return status.head
    except Exception:
        return None


def preview_coverage(
    connection: sqlite3.Connection,
    repo_id: int,
    parsed: ParsedCoverage,
    settings: Settings,
    *,
    revision: str | None = None,
) -> dict[str, Any]:
    """Validate and summarize a report without persisting anything."""
    repository = get_repository_row(connection, repo_id)
    files = {
        str(row["rel_path"]): _CurrentFile(
            int(row["id"]), str(row["rel_path"]), row["content_hash"]
        )
        for row in connection.execute(
            "SELECT id, rel_path, content_hash FROM files WHERE repo_id = ?",
            (repo_id,),
        )
    }
    root = Path(str(repository["root_path"]))
    indexed_paths = set(files)
    warnings = list(parsed.warnings)
    matched_files: list[dict[str, Any]] = []
    unmatched_files: list[dict[str, Any]] = []
    matched_lines = covered_lines = branch_covered = branch_total = 0
    for item in parsed.files:
        rel_path, display, warning = normalize_report_path(item.path, root, indexed_paths)
        if warning:
            _warn(warnings, warning)
        executable = len(item.lines)
        covered = sum(1 for line in item.lines.values() if line.covered)
        if rel_path is None or rel_path not in files:
            unmatched_files.append(
                {
                    "path": display,
                    "executable_lines": executable,
                    "covered_lines": covered,
                    "warning": warning,
                }
            )
            continue
        matched_lines += executable
        covered_lines += covered
        branch_covered += item.branch_covered
        branch_total += item.branch_total
        matched_files.append(
            {
                "file_id": files[rel_path].id,
                "path": rel_path,
                "executable_lines": executable,
                "covered_lines": covered,
                "uncovered_lines": max(0, executable - covered),
                "line_rate": round(covered / executable, 4) if executable else None,
                "branch_covered": item.branch_covered,
                "branch_total": item.branch_total,
            }
        )
    return {
        "repo_id": repo_id,
        "generation": int(repository["index_generation"]),
        "format": parsed.format,
        "revision": revision or current_revision(connection, repo_id, settings),
        "report_timestamp": parsed.report_timestamp,
        "summary": {
            "file_count": len(parsed.files),
            "matched_files": len(matched_files),
            "unmatched_files": len(unmatched_files),
            "executable_lines": matched_lines,
            "covered_lines": covered_lines,
            "uncovered_lines": max(0, matched_lines - covered_lines),
            "line_rate": round(covered_lines / matched_lines, 4) if matched_lines else None,
            "branch_covered": branch_covered,
            "branch_total": branch_total,
        },
        "matched_files": matched_files[:MAX_REPORT_FILES_RETURNED],
        "unmatched_files": unmatched_files[:MAX_REPORT_FILES_RETURNED],
        "truncated": (
            len(matched_files) > MAX_REPORT_FILES_RETURNED
            or len(unmatched_files) > MAX_REPORT_FILES_RETURNED
        ),
        "warnings": warnings[:MAX_REPORT_WARNINGS],
    }


def import_coverage(
    connection: sqlite3.Connection,
    repo_id: int,
    parsed: ParsedCoverage,
    settings: Settings,
    *,
    source_name: str | None,
    revision: str | None,
    report_timestamp: str | None,
    make_active: bool = True,
) -> dict[str, Any]:
    repository = get_repository_row(connection, repo_id)
    if not parsed.files:
        raise AppError(
            "The coverage report contains no file records.",
            code="coverage_report_empty",
            status_code=400,
        )
    files = {
        str(row["rel_path"]): _CurrentFile(
            int(row["id"]), str(row["rel_path"]), row["content_hash"]
        )
        for row in connection.execute(
            "SELECT id, rel_path, content_hash FROM files WHERE repo_id = ?",
            (repo_id,),
        )
    }
    indexed_paths = set(files)
    root = Path(str(repository["root_path"]))
    generation = int(repository["index_generation"])
    warnings = list(parsed.warnings)
    mapped: list[tuple[ParsedFile, _CurrentFile, str | None]] = []
    unmatched: list[tuple[ParsedFile, str, str]] = []
    for item in parsed.files:
        rel_path, display, warning = normalize_report_path(item.path, root, indexed_paths)
        if warning:
            _warn(warnings, warning)
        if rel_path is None or rel_path not in files:
            unmatched.append((item, display, warning or "Unmatched coverage file."))
        else:
            mapped.append((item, files[rel_path], warning))

    matched_lines = sum(len(item.lines) for item, _, _ in mapped)
    covered_lines = sum(
        1 for item, _, _ in mapped for line in item.lines.values() if line.covered
    )
    branch_covered = sum(item.branch_covered for item, _, _ in mapped)
    branch_total = sum(item.branch_total for item, _, _ in mapped)
    revision = revision or current_revision(connection, repo_id, settings)
    summary = {
        "file_count": len(parsed.files),
        "matched_files": len(mapped),
        "unmatched_files": len(unmatched),
        "executable_lines": matched_lines,
        "covered_lines": covered_lines,
        "uncovered_lines": max(0, matched_lines - covered_lines),
        "line_rate": round(covered_lines / matched_lines, 4) if matched_lines else None,
        "declared_line_rate": parsed.declared_line_rate,
        "branch_covered": branch_covered,
        "branch_total": branch_total,
        "format": parsed.format,
    }
    connection.execute("BEGIN IMMEDIATE")
    try:
        if make_active:
            connection.execute(
                "UPDATE coverage_reports SET is_active = 0 WHERE repo_id = ?",
                (repo_id,),
            )
        cursor = connection.execute(
            """
            INSERT INTO coverage_reports (
                repo_id, format, source_name, revision, report_timestamp,
                index_generation, is_active, matched_files, unmatched_files,
                executable_lines, covered_lines, uncovered_lines,
                branch_covered, branch_total, summary_json, warnings_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                repo_id,
                parsed.format,
                (source_name or "")[:200] or None,
                revision,
                report_timestamp or parsed.report_timestamp,
                generation,
                1 if make_active else 0,
                len(mapped),
                len(unmatched),
                matched_lines,
                covered_lines,
                max(0, matched_lines - covered_lines),
                branch_covered,
                branch_total,
                json.dumps(summary, separators=(",", ":")),
                json.dumps(warnings[:MAX_REPORT_WARNINGS], separators=(",", ":")),
            ),
        )
        report_id = int(cursor.lastrowid)
        for item, current, warning in mapped:
            _insert_matched_file(
                connection,
                repo_id=repo_id,
                report_id=report_id,
                parsed_file=item,
                current=current,
                warning=warning,
            )
        for item, display, warning in unmatched:
            executable = len(item.lines)
            covered = sum(1 for line in item.lines.values() if line.covered)
            connection.execute(
                """
                INSERT INTO coverage_files (
                    report_id, repo_id, file_id, rel_path, content_hash, matched,
                    executable_lines, covered_lines, uncovered_lines,
                    branch_covered, branch_total, line_rate, warnings_json
                ) VALUES (?, ?, NULL, ?, NULL, 0, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report_id,
                    repo_id,
                    display[:4096],
                    executable,
                    covered,
                    max(0, executable - covered),
                    item.branch_covered,
                    item.branch_total,
                    round(covered / executable, 4) if executable else None,
                    json.dumps([warning] if warning else [], separators=(",", ":")),
                ),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return report_payload(
        connection,
        report_id,
        settings,
        current_head=revision,
        expected_repo_id=repo_id,
    )


def _insert_matched_file(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    report_id: int,
    parsed_file: ParsedFile,
    current: _CurrentFile,
    warning: str | None,
) -> None:
    executable = len(parsed_file.lines)
    covered = sum(1 for line in parsed_file.lines.values() if line.covered)
    warnings = [warning] if warning else []
    connection.execute(
        """
        INSERT INTO coverage_files (
            report_id, repo_id, file_id, rel_path, content_hash, matched,
            executable_lines, covered_lines, uncovered_lines,
            branch_covered, branch_total, line_rate, warnings_json
        ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            report_id,
            repo_id,
            current.id,
            current.path,
            current.content_hash,
            executable,
            covered,
            max(0, executable - covered),
            parsed_file.branch_covered,
            parsed_file.branch_total,
            round(covered / executable, 4) if executable else None,
            json.dumps(warnings, separators=(",", ":")),
        ),
    )
    valid_lines = {
        number: line
        for number, line in parsed_file.lines.items()
        if 1 <= number <= 10_000_000
    }
    connection.executemany(
        """
        INSERT INTO coverage_lines (
            report_id, repo_id, file_id, rel_path, line, hits, covered
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (report_id, repo_id, current.id, current.path, number, line.hits, 1 if line.covered else 0)
            for number, line in sorted(valid_lines.items())
        ],
    )
    symbols = _file_functions(connection, repo_id, current.id)
    ownership: dict[int, list[tuple[int, bool]]] = {item.id: [] for item in symbols}
    for number, line in valid_lines.items():
        candidates = [
            item for item in symbols if item.start_line <= number <= item.end_line
        ]
        if not candidates:
            continue
        owner = max(candidates, key=lambda item: (item.start_line, -item.end_line))
        ownership[owner.id].append((number, line.covered))
    for item in symbols:
        assigned = ownership[item.id]
        if not assigned:
            status = "NO_EVIDENCE"
            f_covered = f_uncovered = 0
            rate = None
        else:
            f_covered = sum(1 for _, is_covered in assigned if is_covered)
            f_uncovered = len(assigned) - f_covered
            rate = round(f_covered / len(assigned), 4)
            if f_uncovered == 0:
                status = "COVERED"
            elif f_covered == 0:
                status = "UNCOVERED"
            else:
                status = "PARTIALLY_COVERED"
        confidence = "verified" if current.content_hash else "estimated"
        connection.execute(
            """
            INSERT OR REPLACE INTO coverage_functions (
                report_id, repo_id, file_id, symbol_id, rel_path, name, qualname,
                kind, start_line, end_line, status, executable_lines,
                covered_lines, uncovered_lines, line_rate, mapping_confidence,
                warnings_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                report_id,
                repo_id,
                current.id,
                item.id,
                current.path,
                item.name,
                item.qualname,
                item.kind,
                item.start_line,
                item.end_line,
                status,
                len(assigned),
                f_covered,
                f_uncovered,
                rate,
                confidence,
                json.dumps(warnings, separators=(",", ":")),
            ),
        )


def _file_functions(
    connection: sqlite3.Connection, repo_id: int, file_id: int
) -> list[_FunctionRow]:
    rows = connection.execute(
        """
        SELECT id, name, qualname, kind, start_line, end_line
        FROM symbols
        WHERE repo_id = ? AND file_id = ? AND kind IN ('function', 'method')
        ORDER BY start_line, end_line, id
        """,
        (repo_id, file_id),
    ).fetchall()
    return [
        _FunctionRow(
            int(row["id"]),
            str(row["name"]),
            str(row["qualname"]),
            str(row["kind"]),
            int(row["start_line"]),
            int(row["end_line"]),
        )
        for row in rows
    ]


def _warn(warnings: list[str], message: str) -> None:
    if len(warnings) < MAX_REPORT_WARNINGS and message not in warnings:
        warnings.append(message)


def report_payload(
    connection: sqlite3.Connection,
    report_id: int,
    settings: Settings,
    *,
    current_head: str | None = None,
    expected_repo_id: int | None = None,
) -> dict[str, Any]:
    row = connection.execute(
        "SELECT * FROM coverage_reports WHERE id = ?", (report_id,)
    ).fetchone()
    if row is None or (
        expected_repo_id is not None and int(row["repo_id"]) != expected_repo_id
    ):
        raise AppError(
            "Coverage report not found.",
            code="coverage_report_not_found",
            status_code=404,
        )
    repo = get_repository_row(connection, int(row["repo_id"]))
    freshness = _freshness(
        connection,
        row,
        int(repo["index_generation"]),
        current_head=current_head,
    )
    return {
        "id": int(row["id"]),
        "repo_id": int(row["repo_id"]),
        "format": row["format"],
        "source_name": row["source_name"],
        "revision": row["revision"],
        "report_timestamp": row["report_timestamp"],
        "imported_at": row["imported_at"],
        "index_generation": int(row["index_generation"]),
        "is_active": bool(row["is_active"]),
        "matched_files": int(row["matched_files"]),
        "unmatched_files": int(row["unmatched_files"]),
        "executable_lines": int(row["executable_lines"]),
        "covered_lines": int(row["covered_lines"]),
        "uncovered_lines": int(row["uncovered_lines"]),
        "branch_covered": int(row["branch_covered"]),
        "branch_total": int(row["branch_total"]),
        "line_rate": (
            round(int(row["covered_lines"]) / int(row["executable_lines"]), 4)
            if int(row["executable_lines"])
            else None
        ),
        "summary": _json_load(row["summary_json"], {}),
        "warnings": _json_load(row["warnings_json"], []),
        "freshness": freshness,
    }


def _freshness(
    connection: sqlite3.Connection,
    report: sqlite3.Row,
    current_generation: int,
    *,
    current_head: str | None,
) -> dict[str, Any]:
    matched = connection.execute(
        """
        SELECT rel_path, content_hash FROM coverage_files
        WHERE report_id = ? AND matched = 1
        """,
        (int(report["id"]),),
    ).fetchall()
    unmatched = int(report["unmatched_files"])
    stale_files: list[str] = []
    if matched:
        current = {
            str(row["rel_path"]): row["content_hash"]
            for row in connection.execute(
                "SELECT rel_path, content_hash FROM files WHERE repo_id = ?",
                (int(report["repo_id"]),),
            )
        }
        for row in matched:
            path = str(row["rel_path"])
            if path not in current or current[path] != row["content_hash"]:
                stale_files.append(path)
    status = "CURRENT"
    reasons: list[str] = []
    if not matched:
        status = "STALE"
        reasons.append("No coverage files matched the current index.")
    elif int(report["index_generation"]) != current_generation:
        status = "STALE"
        reasons.append(
            f"Report was mapped at generation {int(report['index_generation'])}; "
            f"current generation is {current_generation}."
        )
    elif stale_files:
        status = "STALE"
        reasons.append(
            f"{len(stale_files)} matched file(s) changed after the report was generated."
        )
    elif unmatched:
        status = "PARTIALLY_MATCHED"
        reasons.append(f"{unmatched} report file(s) did not match the current index.")
    else:
        revision = report["revision"]
        if not revision or not current_head:
            status = "UNKNOWN_REVISION"
            reasons.append("The report or repository revision is unavailable.")
        elif _SHA.match(str(revision)) and _SHA.match(str(current_head)):
            if str(revision).lower() != str(current_head).lower():
                status = "STALE"
                reasons.append("The report revision differs from the current Git HEAD.")
            else:
                reasons.append("Revision, generation and matched file hashes agree.")
        else:
            status = "UNKNOWN_REVISION"
            reasons.append("Revision values are not comparable Git commit ids.")
    return {
        "status": status,
        "reasons": reasons,
        "report_generation": int(report["index_generation"]),
        "current_generation": current_generation,
        "revision": report["revision"],
        "current_revision": current_head,
        "matched_files": len(matched),
        "unmatched_files": unmatched,
        "stale_files": stale_files[:20],
        "stale_file_count": len(stale_files),
    }


def _json_load(value: str | None, default: Any) -> Any:
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def list_reports(
    connection: sqlite3.Connection, repo_id: int, settings: Settings
) -> dict[str, Any]:
    repo = get_repository_row(connection, repo_id)
    head = current_revision(connection, repo_id, settings)
    rows = connection.execute(
        "SELECT id FROM coverage_reports WHERE repo_id = ? ORDER BY id DESC",
        (repo_id,),
    ).fetchall()
    reports = [
        report_payload(
            connection,
            int(row["id"]),
            settings,
            current_head=head,
            expected_repo_id=repo_id,
        )
        for row in rows
    ]
    return {
        "repo_id": repo_id,
        "generation": int(repo["index_generation"]),
        "reports": reports,
        "active_report_id": next((item["id"] for item in reports if item["is_active"]), None),
    }


def active_report_id(connection: sqlite3.Connection, repo_id: int) -> int | None:
    row = connection.execute(
        "SELECT id FROM coverage_reports WHERE repo_id = ? AND is_active = 1 "
        "ORDER BY id DESC LIMIT 1",
        (repo_id,),
    ).fetchone()
    if row is None:
        row = connection.execute(
            "SELECT id FROM coverage_reports WHERE repo_id = ? ORDER BY id DESC LIMIT 1",
            (repo_id,),
        ).fetchone()
    return int(row["id"]) if row is not None else None


def summary_payload(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    report_id: int | None = None,
) -> dict[str, Any]:
    repo = get_repository_row(connection, repo_id)
    chosen = report_id or active_report_id(connection, repo_id)
    if chosen is None:
        raise AppError(
            "No coverage report has been imported for this repository.",
            code="coverage_report_not_found",
            status_code=404,
        )
    report = report_payload(connection, chosen, settings, expected_repo_id=repo_id)
    files = connection.execute(
        "SELECT COUNT(*) FROM coverage_files WHERE report_id = ?", (chosen,)
    ).fetchone()[0]
    functions = connection.execute(
        "SELECT COUNT(*) FROM coverage_functions WHERE report_id = ?", (chosen,)
    ).fetchone()[0]
    return {
        "repo_id": repo_id,
        "generation": int(repo["index_generation"]),
        "report": report,
        "file_records": int(files),
        "function_records": int(functions),
    }


def list_files(
    connection: sqlite3.Connection,
    repo_id: int,
    report_id: int,
    *,
    query: str | None = None,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    get_repository_row(connection, repo_id)
    report = connection.execute(
        "SELECT id FROM coverage_reports WHERE id = ? AND repo_id = ?",
        (report_id, repo_id),
    ).fetchone()
    if report is None:
        raise AppError("Coverage report not found.", code="coverage_report_not_found", status_code=404)
    clauses = ["report_id = ?"]
    params: list[object] = [report_id]
    if query:
        clauses.append("rel_path LIKE ?")
        params.append(f"%{query.strip()}%")
    if status == "matched":
        clauses.append("matched = 1")
    elif status == "unmatched":
        clauses.append("matched = 0")
    elif status == "covered":
        clauses.append("matched = 1 AND executable_lines > 0 AND uncovered_lines = 0")
    elif status == "partial":
        clauses.append("matched = 1 AND covered_lines > 0 AND uncovered_lines > 0")
    elif status == "uncovered":
        clauses.append("matched = 1 AND executable_lines > 0 AND covered_lines = 0")
    elif status == "no_evidence":
        clauses.append("matched = 1 AND executable_lines = 0")
    where = " AND ".join(clauses)
    total = connection.execute(
        f"SELECT COUNT(*) FROM coverage_files WHERE {where}", params
    ).fetchone()[0]
    rows = connection.execute(
        f"""
        SELECT id, report_id, file_id, rel_path, matched, executable_lines,
               covered_lines, uncovered_lines, branch_covered, branch_total,
               line_rate, warnings_json
        FROM coverage_files WHERE {where}
        ORDER BY matched DESC, rel_path COLLATE NOCASE
        LIMIT ? OFFSET ?
        """,
        [*params, min(max(limit, 1), 500), max(offset, 0)],
    ).fetchall()
    return {
        "repo_id": repo_id,
        "report_id": report_id,
        "total": int(total),
        "limit": min(max(limit, 1), 500),
        "offset": max(offset, 0),
        "files": [_file_payload(row) for row in rows],
    }


def _file_payload(row: sqlite3.Row) -> dict[str, Any]:
    executable = int(row["executable_lines"])
    covered = int(row["covered_lines"])
    uncovered = int(row["uncovered_lines"])
    matched = bool(row["matched"])
    if not matched:
        status = "UNMATCHED"
    elif executable == 0:
        status = "NO_EVIDENCE"
    elif uncovered == 0:
        status = "COVERED"
    elif covered == 0:
        status = "UNCOVERED"
    else:
        status = "PARTIALLY_COVERED"
    return {
        "id": int(row["id"]),
        "report_id": int(row["report_id"]),
        "file_id": int(row["file_id"]) if row["file_id"] is not None else None,
        "path": row["rel_path"],
        "matched": matched,
        "status": status,
        "executable_lines": executable,
        "covered_lines": covered,
        "uncovered_lines": uncovered,
        "line_rate": row["line_rate"],
        "branch_covered": int(row["branch_covered"]),
        "branch_total": int(row["branch_total"]),
        "warnings": _json_load(row["warnings_json"], []),
    }


def file_detail(
    connection: sqlite3.Connection,
    repo_id: int,
    report_id: int,
    file_id: int,
) -> dict[str, Any]:
    get_repository_row(connection, repo_id)
    row = connection.execute(
        "SELECT * FROM coverage_files WHERE report_id = ? AND repo_id = ? AND file_id = ?",
        (report_id, repo_id, file_id),
    ).fetchone()
    if row is None:
        raise AppError(
            "Coverage file not found.", code="coverage_file_not_found", status_code=404
        )
    lines = connection.execute(
        """
        SELECT line, hits, covered FROM coverage_lines
        WHERE report_id = ? AND file_id = ? ORDER BY line LIMIT ?
        """,
        (report_id, file_id, MAX_FILE_LINES_RETURNED + 1),
    ).fetchall()
    functions = connection.execute(
        """
        SELECT id, symbol_id, rel_path, name, qualname, kind, start_line, end_line,
               status, executable_lines, covered_lines, uncovered_lines, line_rate,
               mapping_confidence, warnings_json
        FROM coverage_functions
        WHERE report_id = ? AND file_id = ? ORDER BY start_line, id
        """,
        (report_id, file_id),
    ).fetchall()
    return {
        "repo_id": repo_id,
        "report_id": report_id,
        "file": _file_payload(row),
        "lines": [
            {"line": int(item["line"]), "hits": item["hits"], "covered": bool(item["covered"])}
            for item in lines[:MAX_FILE_LINES_RETURNED]
        ],
        "lines_truncated": len(lines) > MAX_FILE_LINES_RETURNED,
        "functions": [_function_coverage_payload(item) for item in functions],
    }


def _coverage_function_row(
    connection: sqlite3.Connection,
    report_id: int,
    repo_id: int,
    *,
    symbol_id: int | None,
    path: str | None = None,
    qualname: str | None = None,
    start_line: int | None = None,
) -> sqlite3.Row | None:
    row = None
    if symbol_id is not None:
        row = connection.execute(
            """
            SELECT * FROM coverage_functions
            WHERE report_id = ? AND repo_id = ? AND symbol_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (report_id, repo_id, symbol_id),
        ).fetchone()
    if row is None and path and qualname:
        row = connection.execute(
            """
            SELECT * FROM coverage_functions
            WHERE report_id = ? AND repo_id = ? AND rel_path = ? AND qualname = ?
            ORDER BY ABS(start_line - ?), id DESC LIMIT 1
            """,
            (report_id, repo_id, path, qualname, start_line or 0),
        ).fetchone()
    return row


def _function_coverage_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "symbol_id": int(row["symbol_id"]) if row["symbol_id"] is not None else None,
        "path": row["rel_path"],
        "name": row["name"],
        "qualname": row["qualname"],
        "kind": row["kind"],
        "start_line": int(row["start_line"]),
        "end_line": int(row["end_line"]),
        "status": row["status"],
        "executable_lines": int(row["executable_lines"]),
        "covered_lines": int(row["covered_lines"]),
        "uncovered_lines": int(row["uncovered_lines"]),
        "line_rate": row["line_rate"],
        "mapping_confidence": row["mapping_confidence"],
        "warnings": _json_load(row["warnings_json"], []),
    }


def coverage_summary_for_symbol(
    connection: sqlite3.Connection,
    repo_id: int,
    symbol_id: int,
    settings: Settings,
    report_id: int | None = None,
) -> dict[str, Any]:
    """Compact coverage evidence used by AI structural facts."""
    chosen = report_id or active_report_id(connection, repo_id)
    if chosen is None:
        return {"report": None, "coverage": None, "status": "NO_EVIDENCE"}
    report = report_payload(connection, chosen, settings, expected_repo_id=repo_id)
    symbol = connection.execute(
        """
        SELECT s.name, s.qualname, s.start_line, f.rel_path
        FROM symbols s JOIN files f ON f.id = s.file_id
        WHERE s.repo_id = ? AND s.id = ? AND s.kind IN ('function','method')
        """,
        (repo_id, symbol_id),
    ).fetchone()
    if symbol is None:
        return {"report": report, "coverage": None, "status": "NO_EVIDENCE"}
    row = _coverage_function_row(
        connection,
        chosen,
        repo_id,
        symbol_id=symbol_id,
        path=str(symbol["rel_path"]),
        qualname=str(symbol["qualname"]),
        start_line=int(symbol["start_line"]),
    )
    return {
        "report": report,
        "coverage": _function_coverage_payload(row) if row is not None else None,
        "status": str(row["status"]) if row is not None else "NO_EVIDENCE",
    }


def function_coverage(
    connection: sqlite3.Connection,
    repo_id: int,
    symbol_id: int,
    settings: Settings,
    report_id: int | None = None,
) -> dict[str, Any]:
    repo = get_repository_row(connection, repo_id)
    chosen = report_id or active_report_id(connection, repo_id)
    symbol = connection.execute(
        """
        SELECT s.id, s.name, s.qualname, s.kind, s.start_line, s.end_line,
               s.file_id, f.rel_path
        FROM symbols s JOIN files f ON f.id = s.file_id
        WHERE s.repo_id = ? AND s.id = ? AND s.kind IN ('function','method')
        """,
        (repo_id, symbol_id),
    ).fetchone()
    if symbol is None:
        raise AppError("Function not found.", code="function_not_found", status_code=404)
    coverage = None
    report = None
    if chosen is not None:
        report = report_payload(connection, chosen, settings, expected_repo_id=repo_id)
        row = _coverage_function_row(
            connection,
            chosen,
            repo_id,
            symbol_id=symbol_id,
            path=str(symbol["rel_path"]),
            qualname=str(symbol["qualname"]),
            start_line=int(symbol["start_line"]),
        )
        if row is not None:
            coverage = _function_coverage_payload(row)
            coverage["freshness"] = report["freshness"]
    catalog = get_test_catalog(connection, repo_id, settings)
    static_tests = [
        {
            "id": test_id,
            "name": catalog.by_id[test_id].name,
            "path": catalog.by_id[test_id].path,
            "start_line": catalog.by_id[test_id].start_line,
            "depth": relation.depth,
            "direct": relation.direct,
            "chain": relation.chain,
        }
        for test_id, relation in catalog.function_tests.get(symbol_id, [])
    ]
    return {
        "repo_id": repo_id,
        "generation": int(repo["index_generation"]),
        "report": report,
        "function": {
            "id": int(symbol["id"]),
            "name": symbol["name"],
            "qualname": symbol["qualname"],
            "kind": symbol["kind"],
            "file_id": int(symbol["file_id"]),
            "path": symbol["rel_path"],
            "start_line": int(symbol["start_line"]),
            "end_line": int(symbol["end_line"]),
        },
        "coverage": coverage,
        "coverage_status": coverage["status"] if coverage else "NO_EVIDENCE",
        "static_tests": static_tests,
        "limitations": [
            "Aggregate line coverage does not identify which individual test executed a function.",
            "Line coverage does not prove assertion quality, branch correctness or behavioural correctness.",
            "Static potential tests and runtime-observed coverage are separate kinds of evidence.",
        ],
    }


def coverage_impact(
    connection: sqlite3.Connection,
    repo_id: int,
    function_ids: list[int],
    settings: Settings,
    *,
    report_id: int | None = None,
    depth: int = 6,
) -> dict[str, Any]:
    static = impact_for_functions(connection, repo_id, function_ids, settings, depth=depth)
    chosen = report_id or active_report_id(connection, repo_id)
    report = report_payload(connection, chosen, settings, expected_repo_id=repo_id) if chosen is not None else None
    for entry in static["functions"]:
        symbol_id = entry["function"]["id"]
        coverage = None
        if chosen is not None:
            function = entry["function"]
            row = _coverage_function_row(
                connection,
                chosen,
                repo_id,
                symbol_id=symbol_id,
                path=str(function["file_path"]),
                qualname=str(function["qualname"]),
                start_line=int(function["start_line"]),
            )
            if row is not None:
                coverage = _function_coverage_payload(row)
        entry["coverage"] = coverage
        entry["risk"] = _coverage_risk(entry["risk"], coverage, report)
    levels = [entry["risk"]["level"] for entry in static["functions"]]
    if "HIGH" in levels:
        overall = "HIGH"
    elif "MEDIUM" in levels:
        overall = "MEDIUM"
    elif "INSUFFICIENT_EVIDENCE" in levels:
        overall = "INSUFFICIENT_EVIDENCE"
    else:
        overall = "LOW"
    static["summary"]["overall_risk"] = overall
    static["report"] = report
    static["limitations"] = [
        *static["limitations"],
        "Runtime coverage is aggregate evidence, not per-test attribution.",
        "Stale or missing coverage evidence is reported as uncertainty, not silently trusted.",
    ]
    return static


def _coverage_risk(
    risk: dict[str, Any], coverage: dict[str, Any] | None, report: dict[str, Any] | None
) -> dict[str, Any]:
    factors = list(risk.get("factors", []))
    level = str(risk.get("level", "LOW"))
    if coverage is None:
        factors.append("No runtime coverage evidence for this function")
        return {**risk, "level": level, "factors": factors, "coverage_evidence": "NONE"}
    freshness = report["freshness"]["status"] if report else "UNKNOWN_REVISION"
    status = coverage["status"]
    if freshness == "STALE":
        factors.append("Runtime coverage evidence is stale")
        evidence = "STALE"
    else:
        if freshness == "PARTIALLY_MATCHED":
            factors.append("Coverage evidence only partially matched the current index")
        elif freshness == "UNKNOWN_REVISION":
            factors.append("Coverage revision is unknown; matched file hashes were used")
    if freshness == "STALE":
        pass
    elif status == "COVERED":
        factors.append("All reported executable lines were executed (aggregate evidence)")
        evidence = "COVERED"
    elif status == "PARTIALLY_COVERED":
        factors.append(
            f"{coverage['uncovered_lines']} reported executable line(s) were not executed"
        )
        evidence = "PARTIAL"
        if level == "LOW":
            level = "MEDIUM"
    elif status == "UNCOVERED":
        factors.append(
            f"All {coverage['executable_lines']} reported executable line(s) were unexecuted"
        )
        evidence = "UNCOVERED"
        if level == "LOW":
            level = "MEDIUM"
    elif status == "NO_EVIDENCE":
        factors.append("No reported executable lines overlap this function")
        evidence = "NO_EVIDENCE"
    else:
        factors.append("Coverage evidence could not be mapped reliably")
        evidence = "INSUFFICIENT"
        level = "INSUFFICIENT_EVIDENCE"
    return {
        **risk,
        "level": level,
        "factors": factors,
        "coverage_evidence": evidence,
    }


def coverage_git_impact(
    connection: sqlite3.Connection,
    repo_id: int,
    context,
    runner,
    settings: Settings,
    *,
    report_id: int | None = None,
) -> dict[str, Any]:
    from app.analysis.test_impact import git_test_impact

    result = git_test_impact(connection, repo_id, context, runner, settings)
    chosen = report_id or active_report_id(connection, repo_id)
    report = report_payload(connection, chosen, settings, expected_repo_id=repo_id) if chosen is not None else None
    for entry in result["changed_functions"]:
        symbol_id = entry.get("symbol_id")
        coverage = None
        if chosen is not None:
            row = _coverage_function_row(
                connection,
                chosen,
                repo_id,
                symbol_id=symbol_id,
                path=str(entry.get("path")) if entry.get("path") else None,
                qualname=str(entry.get("qualname")) if entry.get("qualname") else None,
                start_line=int(entry.get("start_line", 0)),
            )
            if row is not None:
                coverage = _function_coverage_payload(row)
        entry["coverage"] = coverage
        entry["risk"] = _coverage_risk(entry["risk"], coverage, report)
    levels = [entry["risk"]["level"] for entry in result["changed_functions"]]
    if "HIGH" in levels:
        overall = "HIGH"
    elif "MEDIUM" in levels:
        overall = "MEDIUM"
    elif "INSUFFICIENT_EVIDENCE" in levels:
        overall = "INSUFFICIENT_EVIDENCE"
    else:
        overall = "LOW"
    result["summary"]["overall_risk"] = overall
    result["report"] = report
    result["limitations"] = [
        *result["limitations"],
        "Runtime coverage is aggregate evidence, not per-test attribution.",
    ]
    return result
