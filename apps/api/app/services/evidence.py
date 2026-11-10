"""Structured evidence, secure source snapshots and freshness validation.

Phase 5.2 keeps SQLite as the source of truth and re-checks the real file before
any stored chunk or symbol becomes context. The full-file SHA-256 stored in
``files.content_hash`` is compared with a fresh hash of the bytes on disk, so a
same-size/same-mtime edit is still detected. ``code_chunks.chunk_hash`` is only
a per-window hash and is **not** used for freshness.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.paths import resolve_within_root
from app.core.security import contains_secret_patterns
from app.indexer.chunks import decode_source, hash_source
from app.indexer.filters import looks_binary
from app.services.search import SearchHit

# Symbol kinds are exactly the CHECK values from the Phase 3 ``symbols`` table.
SYMBOL_EVIDENCE_TYPES = frozenset(
    {
        "function",
        "method",
        "class",
        "interface",
        "type_alias",
        "enum",
        "variable",
        "module",
        "decorator",
    }
)

# Evidence from filename/path hits has no AST node, so it is file metadata.
EVIDENCE_TYPES = SYMBOL_EVIDENCE_TYPES | {"code_chunk", "file_metadata"}

VALIDATION_STATUSES = frozenset(
    {"valid", "stale", "missing", "inaccessible", "rejected_secret", "invalid_range"}
)

TYPE_PRIORITY = {
    "function": 1.0,
    "method": 1.0,
    "class": 1.0,
    "interface": 1.0,
    "type_alias": 1.0,
    "enum": 1.0,
    "variable": 0.9,
    "module": 0.9,
    "decorator": 0.8,
    "code_chunk": 0.78,
    "file_metadata": 0.45,
}


@dataclass(slots=True)
class EvidenceCandidate:
    hit: SearchHit
    evidence_type: str
    base_score: float
    type_priority: float
    coverage: float
    matched_terms: tuple[str, ...]
    total_terms: int
    exact_bonus: float
    dependency_bonus: float
    score: float
    ranking_reason: str
    start_line: int
    end_line: int
    merged_chunks: int = 1

    @property
    def result_id(self) -> str:
        if self.merged_chunks > 1:
            return (
                f"ev:file:{self.hit.file_id}:{self.start_line}:"
                f"{self.end_line}:code_chunk"
            )
        if self.hit.symbol_id is not None:
            return f"ev:sym:{self.hit.symbol_id}"
        if self.hit.chunk_id is not None:
            return f"ev:chunk:{self.hit.chunk_id}"
        return f"ev:file:{self.hit.file_id}:{self.hit.match_type}"


@dataclass(slots=True)
class FileSnapshot:
    file_id: int
    rel_path: str
    status: str
    reason: str
    raw: bytes = b""
    text: str = ""
    sha256: str = ""
    line_count: int = 0
    size_bytes: int = 0
    mtime_ns: int = 0

    @property
    def lines(self) -> list[str]:
        return self.text.splitlines()


@dataclass(slots=True)
class ValidationOutcome:
    status: str
    reason: str
    snapshot: FileSnapshot | None = None
    start_line: int = 0
    end_line: int = 0
    snippet: str = ""
    truncated: bool = False
    truncation_reason: str | None = None

    @property
    def valid(self) -> bool:
        return self.status == "valid"


class SourceSnapshotCache:
    """Read and hash each candidate file at most once per context request."""

    def __init__(self, root: Path, settings: Settings) -> None:
        self._root = root
        self._settings = settings
        self._cache: dict[tuple[int, str], FileSnapshot] = {}

    def inspect(self, file_id: int, rel_path: str) -> FileSnapshot:
        key = (file_id, rel_path)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        snapshot = self._read(file_id, rel_path)
        self._cache[key] = snapshot
        return snapshot

    def _read(self, file_id: int, rel_path: str) -> FileSnapshot:
        try:
            path = resolve_within_root(self._root, tuple(rel_path.split("/")))
        except Exception:
            return FileSnapshot(
                file_id, rel_path, "inaccessible", "path_outside_repository"
            )

        if not path.is_file():
            return FileSnapshot(file_id, rel_path, "missing", "file_not_found")

        try:
            stat = path.stat()
        except PermissionError:
            return FileSnapshot(file_id, rel_path, "inaccessible", "permission_denied")
        except OSError:
            return FileSnapshot(file_id, rel_path, "inaccessible", "stat_failed")

        max_bytes = self._settings.max_file_bytes
        if stat.st_size > max_bytes:
            return FileSnapshot(
                file_id, rel_path, "inaccessible", "file_too_large"
            )

        try:
            with path.open("rb") as handle:
                raw = handle.read(max_bytes + 1)
        except PermissionError:
            return FileSnapshot(file_id, rel_path, "inaccessible", "permission_denied")
        except OSError:
            return FileSnapshot(file_id, rel_path, "inaccessible", "read_failed")

        if len(raw) > max_bytes:
            return FileSnapshot(
                file_id, rel_path, "inaccessible", "file_too_large"
            )
        if looks_binary(raw[:8192]):
            return FileSnapshot(file_id, rel_path, "inaccessible", "binary_file")

        digest = hash_source(raw)
        text = decode_source(raw)
        return FileSnapshot(
            file_id=file_id,
            rel_path=rel_path,
            status="ok",
            reason="read",
            raw=b"",
            text=text,
            sha256=digest,
            line_count=len(text.splitlines()),
            size_bytes=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
        )


def evidence_type_for(hit: SearchHit) -> str:
    if hit.match_type == "symbol":
        kind = hit.symbol_kind or ""
        return kind if kind in SYMBOL_EVIDENCE_TYPES else "file_metadata"
    if hit.match_type == "code":
        return "code_chunk"
    return "file_metadata"


def _clip_lines(
    lines: list[str], start_line: int, max_lines: int
) -> tuple[str, int, bool]:
    """Return snippet, end line and whether the line cap clipped the range."""
    if not lines or max_lines < 1:
        return "", start_line, bool(lines)
    clipped = lines[:max_lines]
    end_line = start_line + len(clipped) - 1
    return "\n".join(clipped), end_line, len(lines) > max_lines


def validate_candidate(
    candidate: EvidenceCandidate,
    *,
    cache: SourceSnapshotCache,
    expected_generation: int | None,
    current_generation: int,
    max_lines_per_item: int,
) -> ValidationOutcome:
    """Validate one candidate against the live filesystem and the index."""
    if expected_generation is not None and expected_generation != current_generation:
        return ValidationOutcome(
            "stale",
            "index_generation_mismatch",
            truncated=False,
        )

    snapshot = cache.inspect(candidate.hit.file_id, candidate.hit.rel_path)
    if snapshot.status != "ok":
        return ValidationOutcome(snapshot.status, snapshot.reason, snapshot=snapshot)

    if contains_secret_patterns(snapshot.text):
        return ValidationOutcome(
            "rejected_secret", "secret_pattern_present", snapshot=snapshot
        )

    indexed_hash = candidate.hit.content_hash
    if not indexed_hash:
        return ValidationOutcome(
            "stale", "missing_indexed_content_hash", snapshot=snapshot
        )
    if snapshot.sha256 != indexed_hash:
        return ValidationOutcome(
            "stale", "content_hash_mismatch", snapshot=snapshot
        )

    if candidate.start_line < 1 or candidate.end_line < candidate.start_line:
        return ValidationOutcome(
            "invalid_range", "invalid_line_range", snapshot=snapshot
        )
    if snapshot.line_count == 0 or candidate.start_line > snapshot.line_count:
        return ValidationOutcome(
            "invalid_range", "range_past_end_of_file", snapshot=snapshot
        )

    effective_end = min(candidate.end_line, snapshot.line_count)
    range_truncated = candidate.end_line > snapshot.line_count
    lines = snapshot.lines[candidate.start_line - 1 : effective_end]
    snippet, end_line, line_truncated = _clip_lines(
        lines, candidate.start_line, max_lines_per_item
    )

    truncated = range_truncated or line_truncated
    reason = None
    if line_truncated:
        reason = "line_limit"
    elif range_truncated:
        reason = "end_of_file"

    return ValidationOutcome(
        "valid",
        "content_hash_matches",
        snapshot=snapshot,
        start_line=candidate.start_line,
        end_line=end_line,
        snippet=snippet,
        truncated=truncated,
        truncation_reason=reason,
    )


def estimate_tokens(text: str) -> int:
    """Deterministic, provider-independent token estimate (ceil chars / 4)."""
    if not text:
        return 0
    return (len(text) + 3) // 4


def candidate_payload(candidate: EvidenceCandidate) -> dict[str, Any]:
    """Ranking metadata shared by selected and excluded evidence."""
    hit = candidate.hit
    return {
        "id": candidate.result_id,
        "file_id": hit.file_id,
        "path": hit.rel_path,
        "name": hit.name,
        "language": hit.language,
        "evidence_type": candidate.evidence_type,
        "symbol_name": hit.symbol_name,
        "symbol_qualname": hit.symbol_qualname,
        "start_line": candidate.start_line,
        "end_line": candidate.end_line,
        "merged_chunks": candidate.merged_chunks,
        "retrieval_method": hit.match_type,
        "ranking": {
            "score": round(candidate.score, 6),
            "reason": candidate.ranking_reason,
            "components": {
                "base_score": round(candidate.base_score, 6),
                "query_coverage": round(candidate.coverage, 6),
                "type_priority": round(candidate.type_priority, 6),
                "exact_bonus": round(candidate.exact_bonus, 6),
                "dependency_bonus": round(candidate.dependency_bonus, 6),
            },
            "matched_terms": list(candidate.matched_terms),
            "query_term_count": candidate.total_terms,
        },
    }
