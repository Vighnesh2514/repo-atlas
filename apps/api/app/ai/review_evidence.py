"""Build bounded, backend-validated review evidence from Phase 8.2 changes.

Only repository-relative paths and live source snapshots are used. Evidence IDs
are generated here; model-provided paths or line numbers are never trusted.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.core.security import contains_secret_patterns, is_secret_file
from app.git.diff import read_file_diff
from app.git.errors import GitInspectionError
from app.git.models import GitContext
from app.git.runner import GitRunner
from app.git.source import read_revision_source
from app.indexer.filters import language_for, looks_binary
from app.services.evidence import SourceSnapshotCache

MAX_REVIEW_CHANGED_FILES = 20
MAX_REVIEW_EVIDENCE = 20
MAX_REVIEW_LINES = 80
MAX_REVIEW_CHARS = 24_000
MAX_EVIDENCE_PER_CHANGED_FILE = 3
MAX_DEPENDENT_EVIDENCE = 5
MAX_TEST_EVIDENCE = 5


@dataclass(slots=True)
class ReviewEvidence:
    id: str
    path: str
    file_id: int | None
    start_line: int
    end_line: int
    language: str | None
    evidence_type: str
    symbol_name: str | None
    revision: str
    relation: str
    snippet: str
    truncated: bool

    def payload(self) -> dict[str, object]:
        return {
            "id": self.id,
            "path": self.path,
            "file_id": self.file_id,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "language": self.language,
            "evidence_type": self.evidence_type,
            "symbol_name": self.symbol_name,
            "revision": self.revision,
            "relation": self.relation,
            "snippet": self.snippet,
            "truncated": self.truncated,
        }


def review_evidence_id(
    *,
    relation: str,
    revision: str,
    path: str,
    start_line: int,
    end_line: int,
) -> str:
    raw = f"{relation}|{revision}|{path}|{start_line}|{end_line}".encode("utf-8")
    return "rev:" + hashlib.sha256(raw).hexdigest()[:24]


def _evidence_id(
    *,
    relation: str,
    revision: str,
    path: str,
    start_line: int,
    end_line: int,
) -> str:
    return review_evidence_id(
        relation=relation,
        revision=revision,
        path=path,
        start_line=start_line,
        end_line=end_line,
    )


def _scope_matches(file: dict[str, Any], scope: str) -> bool:
    if scope == "working":
        return True
    if scope == "staged":
        return bool(file.get("staged"))
    if scope == "unstaged":
        return bool(file.get("unstaged") or file.get("untracked"))
    return False


def _diff_scope(file: dict[str, Any], scope: str) -> str:
    if file.get("untracked"):
        return "untracked"
    if scope == "staged":
        return "staged"
    if scope == "unstaged":
        return "unstaged"
    return "working"


def _clip_range(
    start_line: int, end_line: int, line_count: int, *, context: int = 4
) -> tuple[int, int, bool]:
    if line_count < 1:
        return 1, 1, True
    start = max(1, start_line - context)
    end = min(line_count, max(start_line, end_line) + context)
    return start, end, start > 1 or end < line_count


def _file_row(
    connection: sqlite3.Connection, repo_id: int, path: str
) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT id, rel_path, language, content_hash FROM files WHERE repo_id = ? AND rel_path = ?",
        (repo_id, path),
    ).fetchone()


class _EvidenceBudget:
    def __init__(self) -> None:
        self.items: list[ReviewEvidence] = []
        self.ids: set[str] = set()
        self.characters = 0
        self.truncated = False
        self.excluded: list[dict[str, object]] = []

    def exclude(self, path: str, reason: str) -> None:
        if len(self.excluded) >= 40:
            return
        self.excluded.append({"path": path, "reason": reason})

    def add(
        self,
        *,
        path: str,
        file_id: int | None,
        start_line: int,
        end_line: int,
        language: str | None,
        evidence_type: str,
        symbol_name: str | None,
        revision: str,
        relation: str,
        lines: list[str],
    ) -> bool:
        if len(self.items) >= MAX_REVIEW_EVIDENCE:
            self.truncated = True
            return False
        if not lines:
            return False
        start, end, clipped = _clip_range(start_line, end_line, len(lines))
        snippet_lines = lines[start - 1 : end]
        if len(snippet_lines) > MAX_REVIEW_LINES:
            snippet_lines = snippet_lines[:MAX_REVIEW_LINES]
            end = start + len(snippet_lines) - 1
            clipped = True
        snippet = "\n".join(snippet_lines)
        if not snippet.strip():
            return False
        if self.characters + len(snippet) > MAX_REVIEW_CHARS:
            self.truncated = True
            return False
        evidence_id = _evidence_id(
            relation=relation,
            revision=revision,
            path=path,
            start_line=start,
            end_line=end,
        )
        if evidence_id in self.ids:
            return False
        self.ids.add(evidence_id)
        self.characters += len(snippet)
        self.items.append(
            ReviewEvidence(
                id=evidence_id,
                path=path,
                file_id=file_id,
                start_line=start,
                end_line=end,
                language=language,
                evidence_type=evidence_type,
                symbol_name=symbol_name,
                revision=revision,
                relation=relation,
                snippet=snippet,
                truncated=clipped,
            )
        )
        return True


def _current_snapshot(
    cache: SourceSnapshotCache, path: str, file_id: int | None
) -> tuple[object | None, str | None]:
    snapshot = cache.inspect(file_id or 0, path)
    if snapshot.status != "ok":
        return None, snapshot.reason
    if contains_secret_patterns(snapshot.text):
        return None, "credential_shaped_source"
    return snapshot, None


def _base_lines(
    runner: GitRunner,
    context: GitContext,
    path: str,
    settings: Settings,
) -> tuple[list[str] | None, str | None]:
    source, reason = read_revision_source(
        runner,
        context,
        path=path,
        max_bytes=min(settings.max_file_bytes, 1_048_576),
    )
    if source is None:
        return None, reason or "base_version_unavailable"
    if looks_binary(source[:8192]):
        return None, "binary_base_version"
    text = source.decode("utf-8", "replace")
    if contains_secret_patterns(text):
        return None, "credential_shaped_source"
    return text.splitlines(), None


def _symbol_ranges(file: dict[str, Any], revision: str) -> list[tuple[int, int, str | None]]:
    analysis = file.get("symbol_analysis")
    if not isinstance(analysis, dict):
        return []
    ranges: list[tuple[int, int, str | None]] = []
    for key in ("added", "modified", "renamed", "deleted"):
        for symbol in analysis.get(key, []) or []:
            if not isinstance(symbol, dict):
                continue
            if revision == "HEAD" and key != "deleted":
                continue
            if revision == "working" and key == "deleted":
                continue
            start = symbol.get("start_line")
            end = symbol.get("end_line")
            name = symbol.get("name")
            if isinstance(start, int) and isinstance(end, int):
                ranges.append((start, end, name if isinstance(name, str) else None))
    return ranges[:MAX_EVIDENCE_PER_CHANGED_FILE]


def _add_changed_file_evidence(
    connection: sqlite3.Connection,
    repo_id: int,
    context: GitContext,
    runner: GitRunner,
    settings: Settings,
    file: dict[str, Any],
    scope: str,
    cache: SourceSnapshotCache,
    budget: _EvidenceBudget,
) -> None:
    path = str(file["path"])
    old_path = file.get("old_path") if isinstance(file.get("old_path"), str) else None
    name = path.rsplit("/", 1)[-1]
    old_name = old_path.rsplit("/", 1)[-1] if old_path else None
    if is_secret_file(name) or (old_name is not None and is_secret_file(old_name)):
        budget.exclude(path, "sensitive_filename")
        return
    row = _file_row(connection, repo_id, path)
    file_id = int(row["id"]) if row is not None else None
    language = (
        str(row["language"])
        if row is not None and row["language"]
        else language_for(name)
    )
    deleted = str(file.get("change_type")) == "deleted"

    diff = None
    try:
        diff = read_file_diff(
            connection,
            context,
            runner,
            settings,
            path=path,
            scope=_diff_scope(file, scope),
            context_lines=4,
        )
    except GitInspectionError as error:
        budget.exclude(path, f"diff_unavailable:{error.code}")
    except Exception:
        budget.exclude(path, "diff_unavailable")

    if deleted:
        lines, reason = _base_lines(runner, context, old_path or path, settings)
        if lines is None:
            budget.exclude(old_path or path, reason or "base_version_unavailable")
            return
        ranges = (
            [
                (hunk.old_start, hunk.old_start + max(0, hunk.old_lines - 1), None)
                for hunk in diff.hunks
            ]
            if diff is not None
            else []
        )
        ranges = ranges or _symbol_ranges(file, "HEAD") or [(1, min(40, len(lines)), None)]
        for start, end, symbol_name in ranges[:MAX_EVIDENCE_PER_CHANGED_FILE]:
            budget.add(
                path=old_path or path,
                file_id=file_id,
                start_line=start,
                end_line=end,
                language=language,
                evidence_type="changed_hunk",
                symbol_name=symbol_name,
                revision="HEAD",
                relation="changed",
                lines=lines,
            )
        return

    snapshot, reason = _current_snapshot(cache, path, file_id)
    if snapshot is None:
        budget.exclude(path, reason or "source_unavailable")
        return
    lines = snapshot.lines
    ranges = (
        [
            (hunk.new_start, hunk.new_start + max(0, hunk.new_lines - 1), None)
            for hunk in diff.hunks
        ]
        if diff is not None
        else []
    )
    ranges = ranges or _symbol_ranges(file, "working") or [(1, min(40, len(lines)), None)]
    for start, end, symbol_name in ranges[:MAX_EVIDENCE_PER_CHANGED_FILE]:
        budget.add(
            path=path,
            file_id=file_id,
            start_line=start,
            end_line=end,
            language=language,
            evidence_type="changed_hunk",
            symbol_name=symbol_name,
            revision="working",
            relation="changed",
            lines=lines,
        )

    for start, end, symbol_name in _symbol_ranges(file, "working")[:2]:
        budget.add(
            path=path,
            file_id=file_id,
            start_line=start,
            end_line=end,
            language=language,
            evidence_type="changed_symbol",
            symbol_name=symbol_name,
            revision="working",
            relation="changed_symbol",
            lines=lines,
        )


def _add_context_evidence(
    connection: sqlite3.Connection,
    repo_id: int,
    path: str,
    *,
    limit: int,
    relation: str,
    evidence_type: str,
    cache: SourceSnapshotCache,
    budget: _EvidenceBudget,
    start_hint: int | None = None,
) -> None:
    row = _file_row(connection, repo_id, path)
    file_id = int(row["id"]) if row is not None else None
    snapshot, reason = _current_snapshot(cache, path, file_id)
    if snapshot is None:
        budget.exclude(path, reason or "source_unavailable")
        return
    lines = snapshot.lines
    if start_hint is not None and start_hint > 0:
        start = max(1, start_hint - 2)
    else:
        start = 1
    budget.add(
        path=path,
        file_id=file_id,
        start_line=start,
        end_line=min(len(lines), start + limit - 1),
        language=(
            str(row["language"])
            if row is not None and row["language"]
            else language_for(path.rsplit("/", 1)[-1])
        ),
        evidence_type=evidence_type,
        symbol_name=None,
        revision="working",
        relation=relation,
        lines=lines,
    )


def build_review_context(
    connection: sqlite3.Connection,
    repo_id: int,
    context: GitContext,
    runner: GitRunner,
    settings: Settings,
    *,
    scope: str,
    impact: dict[str, Any],
) -> dict[str, object]:
    changed = [
        file
        for file in impact.get("changed_files", []) or []
        if isinstance(file, dict) and _scope_matches(file, scope)
    ]
    truncated_changes = len(changed) > MAX_REVIEW_CHANGED_FILES or bool(
        (impact.get("meta") or {}).get("changed_truncated")
    )
    changed = changed[:MAX_REVIEW_CHANGED_FILES]
    cache = SourceSnapshotCache(context.root, settings)
    budget = _EvidenceBudget()
    selected_seed_paths: set[str] = set()
    for file in changed:
        selected_seed_paths.add(str(file.get("path")))
        old_path = file.get("old_path")
        if isinstance(old_path, str) and old_path:
            selected_seed_paths.add(old_path)

    changed_symbols: list[dict[str, object]] = []
    for file in changed:
        analysis = file.get("symbol_analysis")
        if not isinstance(analysis, dict):
            continue
        for key in ("added", "modified", "renamed", "deleted"):
            for symbol in analysis.get(key, []) or []:
                if not isinstance(symbol, dict):
                    continue
                changed_symbols.append(
                    {
                        "path": file.get("path"),
                        "old_path": file.get("old_path"),
                        "name": symbol.get("name"),
                        "qualname": symbol.get("qualname"),
                        "kind": symbol.get("kind"),
                        "change": key,
                        "start_line": symbol.get("start_line"),
                        "end_line": symbol.get("end_line"),
                        "ambiguous": symbol.get("ambiguous", False),
                    }
                )

    for file in changed:
        _add_changed_file_evidence(
            connection, repo_id, context, runner, settings, file, scope, cache, budget
        )

    def impact_belongs(item: dict[str, Any]) -> bool:
        impacted = item.get("impacted_by")
        if not isinstance(impacted, list) or not impacted:
            return True
        return bool({str(path) for path in impacted} & selected_seed_paths)

    direct = [
        item
        for item in impact.get("direct_dependents", []) or []
        if isinstance(item, dict) and impact_belongs(item)
    ][:MAX_DEPENDENT_EVIDENCE]
    for item in direct:
        path = str(item.get("path"))
        imports = item.get("dependency_imports", []) or []
        line = None
        if imports and isinstance(imports[0], dict):
            raw_line = imports[0].get("line")
            if isinstance(raw_line, int):
                line = raw_line
        _add_context_evidence(
            connection,
            repo_id,
            path,
            limit=30,
            relation="dependent",
            evidence_type="dependent_context",
            cache=cache,
            budget=budget,
            start_hint=line,
        )

    heuristic_tokens: set[str] = set()
    for file in changed:
        stem = str(file.get("path", "")).rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if len(stem) >= 3:
            heuristic_tokens.add(stem.casefold())
    for symbol in changed_symbols:
        name = symbol.get("name")
        if isinstance(name, str) and len(name) >= 3:
            heuristic_tokens.add(name.rsplit(".", 1)[-1].casefold())

    def test_belongs(item: dict[str, Any]) -> bool:
        if not impact_belongs(item):
            return False
        if item.get("evidence") == "heuristic":
            path = str(item.get("path", "")).casefold()
            return any(token in path for token in heuristic_tokens)
        return True

    tests = [
        item
        for item in impact.get("suggested_tests", []) or []
        if isinstance(item, dict) and test_belongs(item)
    ][:MAX_TEST_EVIDENCE]
    for item in tests:
        _add_context_evidence(
            connection,
            repo_id,
            str(item.get("path")),
            limit=40,
            relation="test",
            evidence_type="test_context",
            cache=cache,
            budget=budget,
        )

    indirect = [
        item
        for item in impact.get("indirect_dependents", []) or []
        if isinstance(item, dict) and impact_belongs(item)
    ][:3]
    for item in indirect:
        _add_context_evidence(
            connection,
            repo_id,
            str(item.get("path")),
            limit=24,
            relation="dependent",
            evidence_type="dependent_context",
            cache=cache,
            budget=budget,
        )

    chains = [
        chain
        for chain in impact.get("dependency_chains", []) or []
        if isinstance(chain, dict) and str(chain.get("seed_path")) in selected_seed_paths
    ][:10]
    freshness = impact.get("freshness", {}) if isinstance(impact.get("freshness"), dict) else {}
    summary = {
        "direct_count": len(direct),
        "indirect_count": len(indirect),
        "test_count": len(tests),
        "changed_file_count": len(changed),
        "changed_symbol_count": len(changed_symbols),
        "freshness_state": freshness.get("state"),
    }
    facts = [
        f"Review scope: {scope}.",
        f"Changed files in scope: {len(changed)}.",
        f"Changed symbols: {len(changed_symbols)}.",
        f"Direct dependents: {len(direct)}; "
        f"transitive dependents: {len(indirect)}.",
        f"Suggested tests: {len(tests)}.",
        f"Index freshness: {freshness.get('state', 'unknown')}.",
    ]
    for chain in chains[:5]:
        chain_path = chain.get("chain")
        if isinstance(chain_path, list):
            facts.append("Dependency chain: " + " -> ".join(str(part) for part in chain_path))

    return {
        "changed_files": changed,
        "changed_symbols": changed_symbols,
        "evidence": [item.payload() for item in budget.items],
        "excluded_evidence": budget.excluded,
        "evidence_truncated": budget.truncated,
        "changed_files_truncated": truncated_changes,
        "facts": facts,
        "freshness": freshness,
        "summary": summary,
        "impact": {
            "direct_dependents": direct,
            "indirect_dependents": indirect,
            "suggested_tests": tests,
            "dependency_chains": chains,
            "cycle_groups": impact.get("cycle_groups", []) or [],
        },
    }
