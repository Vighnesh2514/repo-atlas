"""Short-lived, in-memory store of validated AI review results for export.

Reports are deliberately not persisted to SQLite or disk. The cache exists only
so a browser can request the validated snapshot it just produced without sending
findings back as trusted data. Restarting the API or evicting the entry requires
the user to run the review again.
"""

from __future__ import annotations

import os
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.errors import AppError

MAX_STORED_REPORTS = 100
REPORT_TTL_SECONDS = 60 * 60


@dataclass(slots=True)
class StoredReviewReport:
    report_id: str
    repo_id: int
    root_path: str
    created_at: str
    result: dict[str, Any]
    review_context: dict[str, Any]


_reports: "OrderedDict[tuple[int, str], StoredReviewReport]" = OrderedDict()
_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expired(record: StoredReviewReport) -> bool:
    try:
        created = datetime.fromisoformat(record.created_at)
    except ValueError:
        return True
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (_now() - created).total_seconds() > REPORT_TTL_SECONDS


def _cleanup() -> None:
    for key in [key for key, record in _reports.items() if _expired(record)]:
        _reports.pop(key, None)
    while len(_reports) > MAX_STORED_REPORTS:
        _reports.popitem(last=False)


def _sanitized_result(result: dict[str, Any]) -> dict[str, Any]:
    """Keep only reportable, validated fields; never retain source snippets."""
    return {
        "repo_id": result.get("repo_id"),
        "generation": result.get("generation"),
        "scope": result.get("scope"),
        "status": result.get("status"),
        "findings": result.get("findings", []),
        "citations": result.get("citations", []),
        "warnings": result.get("warnings", []),
        "summary": result.get("summary", {}),
        "missing_context": result.get("missing_context"),
        "context": result.get("context", {}),
        "summary_context": result.get("summary_context", {}),
        "limitations": result.get("limitations", []),
        "freshness": result.get("freshness", {}),
        "git": result.get("git", {}),
        "excluded_evidence": result.get("excluded_evidence", []),
    }


def _sanitized_context(context: dict[str, Any]) -> dict[str, Any]:
    evidence = []
    for item in context.get("evidence", []) or []:
        if not isinstance(item, dict):
            continue
        evidence.append(
            {
                "id": item.get("id"),
                "path": item.get("path"),
                "file_id": item.get("file_id"),
                "start_line": item.get("start_line"),
                "end_line": item.get("end_line"),
                "language": item.get("language"),
                "evidence_type": item.get("evidence_type"),
                "symbol_name": item.get("symbol_name"),
                "revision": item.get("revision"),
                "relation": item.get("relation"),
                "truncated": item.get("truncated", False),
            }
        )
    return {
        "changed_files": context.get("changed_files", []),
        "changed_symbols": context.get("changed_symbols", []),
        "impact": context.get("impact", {}),
        "facts": context.get("facts", []),
        "freshness": context.get("freshness", {}),
        "summary": context.get("summary", {}),
        "evidence": evidence,
        "excluded_evidence": context.get("excluded_evidence", []),
        "evidence_truncated": context.get("evidence_truncated", False),
        "changed_files_truncated": context.get("changed_files_truncated", False),
    }


def register_report(
    repo_id: int,
    result: dict[str, Any],
    review_context: dict[str, Any],
    *,
    root_path: str,
) -> str | None:
    """Store a validated review result and return its opaque report id.

    ``insufficient_evidence`` results are not exportable because they do not
    represent a validated review. ``reviewed`` and ``no_findings`` are.
    """
    status = result.get("status")
    if status not in {"reviewed", "no_findings"}:
        return None
    report_id = "rep_" + uuid.uuid4().hex
    normalized_root = os.path.normcase(str(Path(root_path).resolve()))
    record = StoredReviewReport(
        report_id=report_id,
        repo_id=repo_id,
        root_path=normalized_root,
        created_at=_now().isoformat(),
        result=_sanitized_result(result),
        review_context=_sanitized_context(review_context),
    )
    with _lock:
        _cleanup()
        _reports[(repo_id, report_id)] = record
        _reports.move_to_end((repo_id, report_id))
        _cleanup()
    return report_id


def get_report(repo_id: int, report_id: str) -> StoredReviewReport:
    with _lock:
        _cleanup()
        record = _reports.get((repo_id, report_id))
        if record is None:
            raise AppError(
                "Review report was not found or has expired. Run the review again.",
                code="review_report_not_found",
                status_code=404,
            )
        _reports.move_to_end((repo_id, report_id))
        return record


def clear_repository_reports(repo_id: int) -> None:
    """Remove cached reports when a repository is deleted or replaced."""
    with _lock:
        for key in [key for key in _reports if key[0] == int(repo_id)]:
            _reports.pop(key, None)


def clear_reports() -> None:
    """Test helper; clears all in-memory reports."""
    with _lock:
        _reports.clear()
