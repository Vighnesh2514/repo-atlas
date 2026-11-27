"""Phase 8.2 change impact analysis.

Combines the Phase 8.1 Git change set, the Phase 3 symbol/AST extraction and the
Phase 7 reverse dependency impact analysis. It never executes tests, never
returns source content, and never presents heuristics as verified runtime
behavior.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from app.analysis.freshness import (
    CURRENT,
    PARTIALLY_CURRENT,
    STALE,
    UNAVAILABLE,
    detect_freshness,
)
from app.analysis.graph_cache import get_repository_graph
from app.analysis.impact import ImpactLimits, _is_test_path, analyze_impact
from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import contains_secret_patterns, is_secret_file
from app.git.changes import read_status
from app.git.models import ChangedFile, GitContext
from app.git.runner import GitRunner
from app.git.source import read_revision_source, read_working_source
from app.indexer.chunks import hash_source
from app.indexer.filters import language_for, looks_binary
from app.parsers.base import ParsedSymbol
from app.parsers.engine import parse_source

MAX_CHANGED_FILES = 200
MAX_SYMBOLS_PER_FILE = 100
MAX_IMPACT_SEEDS = 20
MAX_DEPTH = 5
MAX_NODES = 300
MAX_EDGES = 800
MAX_CHAINS = 100
MAX_TESTS = 100
MAX_HEURISTIC_TESTS = 30
MAX_PARSE_BYTES = 1_048_576


@dataclass(frozen=True, slots=True)
class ChangeImpactLimits:
    max_depth: int = MAX_DEPTH
    max_nodes: int = MAX_NODES
    max_edges: int = MAX_EDGES
    max_changed_files: int = MAX_CHANGED_FILES


@dataclass(frozen=True, slots=True)
class _Symbol:
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    signature: str | None
    is_exported: bool
    fingerprint: str


def _symbol_fingerprint(source: bytes, symbol: ParsedSymbol) -> str:
    text = source.decode("utf-8", "replace")
    lines = text.splitlines()
    start = max(0, symbol.start_line - 1)
    end = min(len(lines), symbol.end_line)
    block = list(lines[start:end])
    if block:
        block[0] = block[0].replace(symbol.name, "<symbol>", 1)
    return hash_source("\n".join(block).encode("utf-8"))


def _symbols_from_source(
    source: bytes, language: str
) -> tuple[list[_Symbol] | None, str | None, bool, int]:
    result = parse_source(language, source)
    if result.error is not None:
        return None, result.error, False, 0
    symbols = result.symbols[:MAX_SYMBOLS_PER_FILE]
    return (
        [
            _Symbol(
                name=symbol.name,
                qualname=symbol.qualname,
                kind=symbol.kind,
                start_line=symbol.start_line,
                end_line=symbol.end_line,
                signature=symbol.signature,
                is_exported=symbol.is_exported,
                fingerprint=_symbol_fingerprint(source, symbol),
            )
            for symbol in symbols
        ],
        None,
        result.has_syntax_errors,
        len(result.symbols),
    )


def _symbol_entry(symbol: _Symbol, *, change: str) -> dict[str, object]:
    return {
        "name": symbol.name,
        "qualname": symbol.qualname,
        "kind": symbol.kind,
        "start_line": symbol.start_line,
        "end_line": symbol.end_line,
        "signature": symbol.signature,
        "is_exported": symbol.is_exported,
        "change": change,
        "ambiguous": False,
    }


def _ambiguous_names(symbols: list[_Symbol]) -> set[str]:
    counts: dict[str, int] = {}
    for symbol in symbols:
        counts[symbol.name] = counts.get(symbol.name, 0) + 1
    return {name for name, count in counts.items() if count > 1}


def _compare_symbols(
    base: list[_Symbol], current: list[_Symbol]
) -> dict[str, list[dict[str, object]]]:
    added: list[dict[str, object]] = []
    modified: list[dict[str, object]] = []
    deleted: list[dict[str, object]] = []
    renamed: list[dict[str, object]] = []
    ambiguous = _ambiguous_names(base) | _ambiguous_names(current)

    def groups(items: list[_Symbol]) -> dict[tuple[str, str], list[_Symbol]]:
        result: dict[tuple[str, str], list[_Symbol]] = {}
        for item in items:
            result.setdefault((item.qualname, item.kind), []).append(item)
        for values in result.values():
            values.sort(key=lambda symbol: (symbol.start_line, symbol.name))
        return result

    base_groups = groups(base)
    current_groups = groups(current)
    consumed_current: set[int] = set()
    consumed_base: set[int] = set()

    for key in sorted(set(base_groups) | set(current_groups)):
        old_items = base_groups.get(key, [])
        new_items = current_groups.get(key, [])
        for index, old in enumerate(old_items):
            if index >= len(new_items):
                break
            new = new_items[index]
            consumed_base.add(id(old))
            consumed_current.add(id(new))
            if old.fingerprint != new.fingerprint or old.signature != new.signature:
                entry = _symbol_entry(new, change="modified")
                entry.update(
                    {
                        "old_start_line": old.start_line,
                        "old_end_line": old.end_line,
                        "old_signature": old.signature,
                    }
                )
                entry["ambiguous"] = new.name in ambiguous
                modified.append(entry)

    base_left = [item for item in base if id(item) not in consumed_base]
    current_left = [item for item in current if id(item) not in consumed_current]

    base_fp: dict[str, list[_Symbol]] = {}
    current_fp: dict[str, list[_Symbol]] = {}
    for item in base_left:
        base_fp.setdefault(item.fingerprint, []).append(item)
    for item in current_left:
        current_fp.setdefault(item.fingerprint, []).append(item)

    renamed_base: set[int] = set()
    renamed_current: set[int] = set()
    for old in base_left:
        candidates = [
            item
            for item in current_fp.get(old.fingerprint, [])
            if item.kind == old.kind
            and item.name != old.name
            and id(item) not in renamed_current
        ]
        if len(base_fp.get(old.fingerprint, [])) != 1 or len(candidates) != 1:
            continue
        new = candidates[0]
        if len(current_fp.get(old.fingerprint, [])) != 1:
            continue
        renamed_base.add(id(old))
        renamed_current.add(id(new))
        entry = _symbol_entry(new, change="renamed")
        entry.update(
            {
                "old_name": old.name,
                "old_qualname": old.qualname,
                "old_start_line": old.start_line,
                "old_end_line": old.end_line,
                "old_signature": old.signature,
            }
        )
        entry["ambiguous"] = new.name in ambiguous or old.name in ambiguous
        renamed.append(entry)

    for item in base_left:
        if id(item) in renamed_base:
            continue
        entry = _symbol_entry(item, change="deleted")
        entry["ambiguous"] = item.name in ambiguous
        deleted.append(entry)
    for item in current_left:
        if id(item) in renamed_current:
            continue
        entry = _symbol_entry(item, change="added")
        entry["ambiguous"] = item.name in ambiguous
        added.append(entry)

    for values in (added, modified, deleted, renamed):
        values.sort(
            key=lambda item: (
                int(item.get("start_line", 0)),
                str(item.get("qualname", "")),
            )
        )
    return {
        "added": added,
        "modified": modified,
        "deleted": deleted,
        "renamed": renamed,
    }


def _unavailable(reason: str, **extra: object) -> dict[str, object]:
    return {
        "status": "unavailable",
        "reason": reason,
        "base_available": False,
        "current_available": False,
        "language": None,
        "added": [],
        "modified": [],
        "deleted": [],
        "renamed": [],
        "counts": {
            "added": 0,
            "modified": 0,
            "deleted": 0,
            "renamed": 0,
            "total": 0,
        },
        "truncated": False,
        **extra,
    }


def _analyze_file_symbols(
    context: GitContext,
    runner: GitRunner,
    settings: Settings,
    change: ChangedFile,
    *,
    head_available: bool,
) -> dict[str, object]:
    name = change.path.rsplit("/", 1)[-1]
    old_name = (
        change.old_path.rsplit("/", 1)[-1] if change.old_path else None
    )
    if is_secret_file(name) or (old_name is not None and is_secret_file(old_name)):
        return _unavailable("Sensitive filenames are not parsed for symbol comparison.")
    language = language_for(name)
    if language is None:
        return _unavailable("Symbol comparison is unavailable for this file type.")
    if change.binary:
        return _unavailable("Binary files are not parsed for symbol comparison.")

    max_bytes = min(settings.max_file_bytes, MAX_PARSE_BYTES)
    base_expected = (
        head_available
        and change.change_type not in {"added", "untracked", "copied"}
    )
    current_expected = change.change_type != "deleted"
    base_path = change.old_path or change.path

    base_source: bytes | None = None
    base_reason: str | None = None
    if base_expected:
        base_source, base_reason = read_revision_source(
            runner, context, path=base_path, max_bytes=max_bytes
        )
        if base_source is not None and looks_binary(base_source[:8192]):
            base_source = None
            base_reason = "The Git base version is binary."

    current_source: bytes | None = None
    current_reason: str | None = None
    if current_expected:
        current_source, current_reason = read_working_source(
            context.root, change.path, max_bytes=max_bytes
        )
        if current_source is not None and looks_binary(current_source[:8192]):
            current_source = None
            current_reason = "The working-tree file is binary."

    base_symbols: list[_Symbol] | None = None
    current_symbols: list[_Symbol] | None = None
    base_partial = False
    current_partial = False
    base_truncated = False
    current_truncated = False
    if base_source is not None:
        if contains_secret_patterns(base_source.decode("utf-8", "replace")):
            base_source = None
            base_reason = "The Git base version contains credential-shaped content and is not analyzed."
        if base_source is not None:
            base_symbols, base_error, base_partial, base_total = _symbols_from_source(
                base_source, language
            )
            if base_error is not None:
                base_reason = base_error
                base_symbols = None
            else:
                base_truncated = base_total > MAX_SYMBOLS_PER_FILE
    if current_source is not None:
        if contains_secret_patterns(current_source.decode("utf-8", "replace")):
            current_source = None
            current_reason = "The working-tree file contains credential-shaped content and is not analyzed."
        if current_source is not None:
            current_symbols, current_error, current_partial, current_total = _symbols_from_source(
                current_source, language
            )
            if current_error is not None:
                current_reason = current_error
                current_symbols = None
            else:
                current_truncated = current_total > MAX_SYMBOLS_PER_FILE

    base_available = base_symbols is not None
    current_available = current_symbols is not None
    reasons = [
        reason
        for reason in (base_reason, current_reason)
        if reason is not None
    ]
    if base_expected and not base_available and base_reason is None:
        reasons.append("The Git base version is unavailable.")
    if current_expected and not current_available and current_reason is None:
        reasons.append("The working-tree version is unavailable.")

    if not base_available and not current_available:
        return _unavailable(
            " ".join(dict.fromkeys(reasons)) or "No parseable source is available.",
            base_available=False,
            current_available=False,
            language=language,
        )

    # If an expected side failed to parse, do not invent a one-sided diff.
    failed_expected_side = (
        (base_expected and not base_available)
        or (current_expected and not current_available)
    )
    if failed_expected_side:
        return {
            "status": "partial",
            "reason": " ".join(dict.fromkeys(reasons))
            or "One side of the symbol comparison is unavailable.",
            "base_available": base_available,
            "current_available": current_available,
            "language": language,
            "added": [],
            "modified": [],
            "deleted": [],
            "renamed": [],
            "counts": {
                "added": 0,
                "modified": 0,
                "deleted": 0,
                "renamed": 0,
                "total": 0,
            },
            "truncated": base_truncated or current_truncated,
        }

    changes = _compare_symbols(base_symbols or [], current_symbols or [])
    counts = {key: len(value) for key, value in changes.items()}
    counts["total"] = sum(counts.values())
    partial = base_partial or current_partial
    if partial:
        reasons.append("Syntax errors were present; symbol extraction is partial.")
    return {
        "status": "partial" if partial else "complete",
        "reason": " ".join(dict.fromkeys(reasons)) if reasons else None,
        "base_available": base_available,
        "current_available": current_available,
        "language": language,
        **changes,
        "counts": counts,
        "truncated": base_truncated or current_truncated,
    }


def _changed_symbol_names(analysis: dict[str, object]) -> set[str]:
    names: set[str] = set()
    for key in ("added", "modified", "deleted", "renamed"):
        for item in analysis.get(key, []) or []:
            if isinstance(item, dict):
                for field in ("name", "qualname", "old_name", "old_qualname"):
                    value = item.get(field)
                    if isinstance(value, str) and value:
                        names.add(value)
                        names.add(value.rsplit(".", 1)[-1])
    return names


def _seed_paths(change: ChangedFile, indexed_paths: set[str]) -> list[str]:
    candidates: list[str] = []
    if change.change_type == "deleted":
        candidates = [change.old_path or change.path]
    elif change.change_type in {"renamed", "copied"} and change.old_path:
        candidates = [change.old_path, change.path]
    else:
        candidates = [change.path]
    result: list[str] = []
    for path in candidates:
        if path and path in indexed_paths and path not in result:
            result.append(path)
    return result


def _confidence(item: dict[str, Any]) -> str:
    imports = item.get("dependency_imports") or []
    if imports and all(
        isinstance(declaration, dict)
        and declaration.get("confidence") == "verified"
        for declaration in imports
    ):
        return "verified"
    return "estimated"


def _merge_impacts(
    payloads: list[tuple[dict[str, Any], str, set[str], set[str]]],
    *,
    changed_paths: set[str],
) -> tuple[list[dict[str, object]], list[dict[str, object]], list[list[str]], bool]:
    merged: dict[int, dict[str, Any]] = {}
    cycle_groups: list[list[str]] = []
    seen_cycles: set[tuple[str, ...]] = set()

    for payload, seed_path, symbol_names, ambiguous_names in payloads:
        for group in payload.get("cycle_groups", []):
            key = tuple(group)
            if key not in seen_cycles:
                seen_cycles.add(key)
                cycle_groups.append(group)
        for item in [
            *payload.get("direct_dependents", []),
            *payload.get("indirect_dependents", []),
        ]:
            node_id = int(item["id"])
            depth = int(item["depth"])
            imported_names = [
                str(name)
                for name in item.get("imported_names", [])
                if isinstance(name, str)
            ]
            matched = sorted(
                {
                    name
                    for name in imported_names
                    if depth == 1
                    and (name in symbol_names or name.rsplit(".", 1)[-1] in symbol_names)
                }
            )
            ambiguous_match = any(
                name in ambiguous_names or name.rsplit(".", 1)[-1] in ambiguous_names
                for name in matched
            )
            existing = merged.get(node_id)
            if existing is None or depth < int(existing["depth"]):
                previous_impacted = list(existing.get("impacted_by", [])) if existing else []
                previous_matched = set(existing.get("_matched", set())) if existing else set()
                previous_ambiguous = bool(existing.get("_ambiguous_match", False)) if existing else False
                merged[node_id] = {**item}
                merged[node_id]["impacted_by"] = previous_impacted
                merged[node_id]["_matched"] = previous_matched | set(matched)
                merged[node_id]["_ambiguous_match"] = previous_ambiguous or ambiguous_match
            else:
                existing["_matched"] = set(existing.get("_matched", set())) | set(matched)
                existing["_ambiguous_match"] = bool(
                    existing.get("_ambiguous_match", False)
                ) or ambiguous_match
            merged[node_id].setdefault("impacted_by", [])
            if seed_path not in merged[node_id]["impacted_by"]:
                merged[node_id]["impacted_by"].append(seed_path)

    nodes: list[dict[str, object]] = []
    for item in merged.values():
        matched = item.pop("_matched", set())
        symbol_ambiguous = bool(item.pop("_ambiguous_match", False))
        symbol_match = bool(matched)
        item["impacted_by"] = sorted(set(item.get("impacted_by", [])))
        item["changed_file"] = str(item["path"]) in changed_paths
        item["confidence"] = _confidence(item)
        item["symbol_match"] = symbol_match
        item["symbol_match_ambiguous"] = symbol_match and symbol_ambiguous
        if symbol_match:
            item["symbol_match_reason"] = (
                "Import name matches a changed symbol name; the changed file has "
                "duplicate names, so the binding is ambiguous."
                if symbol_ambiguous
                else "Import declaration matches a changed symbol name."
            )
            if int(item["depth"]) == 1:
                item["relationship"] = (
                    "direct_symbol_name_ambiguous"
                    if symbol_ambiguous
                    else "direct_symbol_name_import"
                )
        item["evidence"] = "static_import"
        nodes.append(item)

    nodes.sort(
        key=lambda item: (
            int(item["depth"]),
            -int(item["score"]),
            str(item["path"]).casefold(),
            int(item["id"]),
        )
    )
    direct = [item for item in nodes if int(item["depth"]) == 1]
    indirect = [item for item in nodes if int(item["depth"]) > 1]
    return direct, indirect, cycle_groups, False


def _chains_for(
    direct: list[dict[str, object]],
    indirect: list[dict[str, object]],
) -> list[dict[str, object]]:
    chains: dict[tuple[str, ...], dict[str, object]] = {}
    for item in [*direct, *indirect]:
        chain = item.get("dependency_chain")
        if not isinstance(chain, list) or not chain:
            continue
        key = tuple(str(part) for part in chain)
        if key in chains:
            continue
        chains[key] = {
            "seed_path": key[0],
            "dependent_path": key[-1],
            "chain": list(key),
            "depth": int(item["depth"]),
            "confidence": item["confidence"],
            "relationship": item["relationship"],
        }
    ordered = sorted(
        chains.values(),
        key=lambda item: (int(item["depth"]), str(item["dependent_path"]), tuple(item["chain"])),
    )
    return ordered[:MAX_CHAINS]


def _test_suggestions(
    direct: list[dict[str, object]],
    indirect: list[dict[str, object]],
    *,
    indexed_test_paths: list[str],
    changed_file_paths: list[str],
    changed_symbol_names: set[str],
) -> tuple[list[dict[str, object]], bool]:
    suggestions: dict[str, dict[str, object]] = {}
    for item in [*direct, *indirect]:
        if not item.get("is_test"):
            continue
        path = str(item["path"])
        reasons = [
            str(reason) for reason in item.get("test_reasons", []) if isinstance(reason, str)
        ]
        if not reasons:
            reasons = ["Reachable through resolved reverse imports"]
        suggestions[path] = {
            "path": path,
            "evidence": "discovered",
            "reasons": reasons,
            "confidence": item["confidence"],
            "direct": bool(item["direct"]),
            "depth": int(item["depth"]),
            "dependency_chain": item.get("dependency_chain", []),
            "impacted_by": item.get("impacted_by", []),
        }

    tokens: list[tuple[str, str]] = []
    for path in changed_file_paths:
        stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if len(stem) >= 3:
            tokens.append((stem.casefold(), f"test path references changed file '{stem}'"))
    for name in sorted(changed_symbol_names):
        short = name.rsplit(".", 1)[-1]
        if len(short) >= 3:
            tokens.append((short.casefold(), f"test path references changed symbol '{short}'"))

    heuristic = 0
    truncated = False
    for path in indexed_test_paths:
        if path in suggestions:
            continue
        folded = path.casefold()
        matched = [reason for token, reason in tokens if token in folded]
        if not matched:
            continue
        if heuristic >= MAX_HEURISTIC_TESTS:
            truncated = True
            break
        heuristic += 1
        suggestions[path] = {
            "path": path,
            "evidence": "heuristic",
            "reasons": sorted(set(matched)),
            "confidence": "heuristic",
            "direct": False,
            "depth": 0,
            "dependency_chain": [],
            "impacted_by": [],
        }

    ordered = sorted(
        suggestions.values(),
        key=lambda item: (
            0 if item["evidence"] == "discovered" else 1,
            str(item["path"]).casefold(),
        ),
    )
    if len(ordered) > MAX_TESTS:
        truncated = True
        ordered = ordered[:MAX_TESTS]
    return ordered, truncated


def analyze_change_impact(
    connection: sqlite3.Connection,
    repo_id: int,
    context: GitContext,
    runner: GitRunner,
    settings: Settings,
    *,
    limits: ChangeImpactLimits,
) -> dict[str, object]:
    status, meta = read_status(connection, context, runner)
    changed = list(status.changed)
    changed_truncated = len(changed) > limits.max_changed_files
    changed = changed[: limits.max_changed_files]

    indexed_rows = connection.execute(
        "SELECT rel_path, import_count FROM files WHERE repo_id = ?",
        (repo_id,),
    ).fetchall()
    indexed_paths = {str(row["rel_path"]) for row in indexed_rows}
    indexed_test_paths = sorted(
        (path for path in indexed_paths if _is_test_path(path)),
        key=str.casefold,
    )

    freshness = detect_freshness(
        connection,
        repo_id,
        context.root,
        changed_paths=[change.path for change in changed],
        settings=settings,
    )
    head_available = bool(status.head) and not status.empty_repo

    changed_files: list[dict[str, object]] = []
    seeds: list[dict[str, object]] = []
    symbols_truncated = False
    changed_symbol_names: set[str] = set()
    for change in changed:
        analysis = _analyze_file_symbols(
            context, runner, settings, change, head_available=head_available
        )
        changed_symbol_names |= _changed_symbol_names(analysis)
        symbols_truncated = symbols_truncated or bool(analysis.get("truncated"))
        seed_paths = _seed_paths(change, indexed_paths)
        for seed in seed_paths:
            seeds.append(
                {
                    "path": seed,
                    "changed_path": change.path,
                    "symbol_names": _changed_symbol_names(analysis),
                    "ambiguous_names": {
                        str(item.get("name"))
                        for key in ("added", "modified", "deleted", "renamed")
                        for item in analysis.get(key, []) or []
                        if isinstance(item, dict) and item.get("ambiguous")
                    },
                }
            )
        changed_files.append(
            {
                "path": change.path,
                "old_path": change.old_path,
                "change_type": change.change_type,
                "staged": change.staged,
                "unstaged": change.unstaged,
                "untracked": change.untracked,
                "binary": change.binary,
                "additions": change.additions,
                "deletions": change.deletions,
                "index_state": change.index_state,
                "indexed": bool(seed_paths),
                "warnings": list(change.warnings),
                "symbol_analysis": analysis,
            }
        )

    # Preserve deterministic seed ordering and avoid duplicate impact runs.
    seed_map: dict[str, dict[str, object]] = {}
    for seed in seeds:
        seed_map.setdefault(str(seed["path"]), seed)
    seeds = list(seed_map.values())[:MAX_IMPACT_SEEDS]
    seeds_truncated = len(seed_map) > len(seeds)

    direct: list[dict[str, object]] = []
    indirect: list[dict[str, object]] = []
    cycle_groups: list[list[str]] = []
    impact_truncated = False
    impact_warnings: list[str] = []
    generation = int(freshness["generation"])
    if freshness["state"] != UNAVAILABLE and seeds:
        per_seed_nodes = max(20, min(limits.max_nodes, 120))
        per_seed_edges = max(40, min(limits.max_edges, 300))
        payloads: list[tuple[dict[str, Any], str, set[str], set[str]]] = []
        for seed in seeds:
            try:
                payload = analyze_impact(
                    connection,
                    repo_id,
                    path=str(seed["path"]),
                    symbol_id=None,
                    limits=ImpactLimits(
                        max_depth=limits.max_depth,
                        max_nodes=per_seed_nodes,
                        max_edges=per_seed_edges,
                    ),
                )
            except AppError:
                impact_warnings.append(
                    f"{seed['path']}: this changed file is not available in the indexed dependency graph."
                )
                continue
            generation = max(generation, int(payload.get("generation", generation)))
            payloads.append(
                (
                    payload,
                    str(seed["path"]),
                    set(seed["symbol_names"]),
                    set(seed["ambiguous_names"]),
                )
            )
            if payload.get("summary", {}).get("partial"):
                impact_truncated = True
        direct, indirect, cycle_groups, _ = _merge_impacts(
            payloads, changed_paths={str(change["path"]) for change in changed_files}
        )
    elif freshness["state"] == UNAVAILABLE:
        impact_warnings.append(
            "Dependency impact was not computed because no successful index is available."
        )
    elif not seeds:
        impact_warnings.append(
            "No changed file is present in the indexed dependency graph; dependency impact is unavailable."
        )

    total_impact_limit = limits.max_nodes
    if len(direct) + len(indirect) > total_impact_limit:
        impact_truncated = True
        direct = direct[:total_impact_limit]
        remaining = max(0, total_impact_limit - len(direct))
        indirect = indirect[:remaining]
    chains = _chains_for(direct, indirect)
    tests, tests_truncated = _test_suggestions(
        direct,
        indirect,
        indexed_test_paths=indexed_test_paths,
        changed_file_paths=[str(change["path"]) for change in changed_files],
        changed_symbol_names=changed_symbol_names,
    )

    # The generation check only notices a completed re-index. Re-run freshness
    # so a working-tree edit during the analysis (which does not change the
    # generation) cannot leave impact_verified=true on stale source.
    if freshness["state"] in {CURRENT, PARTIALLY_CURRENT}:
        rechecked = detect_freshness(
            connection,
            repo_id,
            context.root,
            changed_paths=[change.path for change in changed],
            settings=settings,
        )
        if (
            rechecked["state"] != freshness["state"]
            or rechecked["stale_count"] != freshness["stale_count"]
            or rechecked["content_verified"] != freshness["content_verified"]
        ):
            freshness = rechecked
            freshness["message"] = (
                f"{rechecked['message']} A filesystem change was detected while "
                "the analysis was running."
            )
            freshness["reindex_recommended"] = True
            impact_truncated = True
            impact_warnings.append(
                "A filesystem change was detected during analysis; the result is provisional."
            )

    # A re-index that finishes during the request invalidates the snapshot.
    latest = connection.execute(
        "SELECT index_generation FROM repos WHERE id = ?", (repo_id,)
    ).fetchone()
    current_generation = int(latest["index_generation"]) if latest is not None else generation
    if current_generation != int(freshness["generation"]):
        freshness["state"] = STALE
        freshness["message"] = (
            "The repository generation changed while the analysis was running. "
            "The result may mix index snapshots; re-index and refresh before relying on it."
        )
        freshness["reindex_recommended"] = True
        impact_truncated = True
    generation = current_generation

    partial = bool(
        changed_truncated
        or symbols_truncated
        or seeds_truncated
        or impact_truncated
        or tests_truncated
        or freshness["state"] != CURRENT
        or impact_warnings
    )
    symbol_counts = {
        "added": sum(
            int(file["symbol_analysis"]["counts"]["added"]) for file in changed_files
        ),
        "modified": sum(
            int(file["symbol_analysis"]["counts"]["modified"]) for file in changed_files
        ),
        "deleted": sum(
            int(file["symbol_analysis"]["counts"]["deleted"]) for file in changed_files
        ),
        "renamed": sum(
            int(file["symbol_analysis"]["counts"]["renamed"]) for file in changed_files
        ),
    }
    symbol_counts["total"] = sum(symbol_counts.values())
    discovered_tests = sum(1 for item in tests if item["evidence"] == "discovered")
    heuristic_tests = sum(1 for item in tests if item["evidence"] == "heuristic")
    max_depth = max(
        (int(item["depth"]) for item in [*direct, *indirect]),
        default=0,
    )

    limitations = [
        "Impact follows resolved local static imports only. External, unresolved and ambiguous declarations are excluded.",
        "A static import is not a runtime call. Dependency chains do not prove runtime behavior or data flow.",
        "Changed symbols are compared between the working tree and HEAD with Tree-sitter. Unsupported, binary, sensitive and oversized files are reported as unavailable.",
        "Test suggestions are discovery heuristics backed by reverse imports where available. No test was executed and no result is claimed.",
        "When freshness is partially_current or stale, the dependency graph reflects the last successful index rather than the current working tree.",
        "Deleted and untracked files may have no current graph node; their symbols and impact are reported from the available side only.",
    ]
    if freshness["state"] == PARTIALLY_CURRENT:
        limitations.append(
            "The index is partially current; direct and transitive impact is not verified as current impact."
        )
    if freshness["state"] == STALE:
        limitations.append(
            "The index is stale or being rebuilt; impact results are provisional."
        )
    if freshness["state"] == UNAVAILABLE:
        limitations.append(
            "No successful index is available; only changed-file and symbol information is returned."
        )

    return {
        "repo_id": repo_id,
        "generation": generation,
        "git": {
            "branch": status.branch,
            "head": status.head,
            "head_short": status.head_short,
            "detached": status.detached,
            "empty_repo": status.empty_repo,
            "base_revision": "HEAD" if head_available else None,
        },
        "freshness": freshness,
        "changed_files": changed_files,
        "direct_dependents": direct,
        "indirect_dependents": indirect,
        "dependency_chains": chains,
        "suggested_tests": tests,
        "cycle_groups": cycle_groups,
        "summary": {
            "changed_file_count": len(changed_files),
            "changed_symbol_count": symbol_counts["total"],
            "added_symbol_count": symbol_counts["added"],
            "modified_symbol_count": symbol_counts["modified"],
            "deleted_symbol_count": symbol_counts["deleted"],
            "renamed_symbol_count": symbol_counts["renamed"],
            "direct_count": len(direct),
            "indirect_count": len(indirect),
            "affected_count": len(direct) + len(indirect),
            "test_count": len(tests),
            "discovered_test_count": discovered_tests,
            "heuristic_test_count": heuristic_tests,
            "max_depth_reached": max_depth,
            "cycle_detected": bool(cycle_groups),
            "partial": partial,
            "truncated": bool(
                changed_truncated
                or symbols_truncated
                or seeds_truncated
                or impact_truncated
                or tests_truncated
            ),
            "impact_verified": freshness["state"] == CURRENT and not partial,
            "freshness_state": freshness["state"],
            "ranking_note": "Dependency order and depth are structural signals, not probabilities or runtime proof.",
        },
        "limitations": limitations,
        "meta": {
            "max_changed_files": limits.max_changed_files,
            "returned_changed_files": len(changed_files),
            "max_symbols_per_file": MAX_SYMBOLS_PER_FILE,
            "returned_symbols": symbol_counts["total"],
            "max_depth": limits.max_depth,
            "max_nodes": limits.max_nodes,
            "max_edges": limits.max_edges,
            "returned_nodes": len(direct) + len(indirect),
            "max_chains": MAX_CHAINS,
            "returned_chains": len(chains),
            "max_tests": MAX_TESTS,
            "returned_tests": len(tests),
            "changed_truncated": changed_truncated,
            "symbols_truncated": symbols_truncated,
            "seeds_truncated": seeds_truncated,
            "impact_truncated": impact_truncated,
            "tests_truncated": tests_truncated,
            "truncated": bool(
                changed_truncated
                or symbols_truncated
                or seeds_truncated
                or impact_truncated
                or tests_truncated
            ),
            "warnings": impact_warnings,
            "suggestion": (
                "Re-index the repository, reduce the change set, or increase the depth/node limits to inspect more of the dependency closure."
                if partial
                else None
            ),
        },
    }
