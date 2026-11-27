"""Reverse dependency and bounded transitive impact analysis.

The analysis reuses the immutable ``RepositoryGraph`` built from resolved local
import edges. It never creates a second graph, never reads repository files and
never claims that a static import is a runtime call.
"""

from __future__ import annotations

import sqlite3
from collections import deque
from dataclasses import dataclass
from typing import Any

import networkx as nx

from app.analysis.graph import RepositoryGraph, edge_payload, node_payload
from app.analysis.graph_cache import get_repository_graph
from app.core.errors import AppError
from app.core.paths import normalize_relative_path, relative_to_posix

_TEST_DIRECTORIES = frozenset(
    {"test", "tests", "__tests__", "spec", "specs", "e2e", "testing"}
)
_TEST_FILE_SUFFIXES = (".test.", ".spec.")
_MAX_SYMBOLS = 100
_MAX_DISCOVERY_NODES = 2000


@dataclass(frozen=True, slots=True)
class ImpactLimits:
    max_depth: int = 5
    max_nodes: int = 200
    max_edges: int = 600


def _is_test_path(path: str) -> bool:
    parts = path.casefold().split("/")
    name = parts[-1]
    directories = set(parts[:-1])
    if directories & _TEST_DIRECTORIES:
        return True
    if name.startswith("test_") and name.endswith((".py", ".pyi")):
        return True
    if name.endswith("_test.py") or name.endswith("_test.pyi"):
        return True
    if any(marker in name for marker in _TEST_FILE_SUFFIXES):
        return True
    return name.startswith("test.") or name.startswith("spec.")


def _path_key(view: RepositoryGraph, node_id: int) -> tuple[str, int]:
    return (str(view.nodes[node_id]["path"]).casefold(), node_id)


def _node_for_path(view: RepositoryGraph, raw_path: str) -> int:
    segments = normalize_relative_path(raw_path)
    rel_path = relative_to_posix(segments)
    for node_id, node in view.nodes.items():
        if str(node["path"]) == rel_path:
            return node_id
    raise AppError(
        "That file is not part of the indexed repository.",
        code="impact_file_not_found",
        status_code=404,
    )


def _symbol_row(
    connection: sqlite3.Connection, repo_id: int, file_id: int, symbol_id: int
) -> sqlite3.Row:
    row = connection.execute(
        """
        SELECT id, repo_id, file_id, name, qualname, kind, start_line, end_line,
               signature, is_exported, visibility
        FROM symbols
        WHERE id = ? AND repo_id = ? AND file_id = ?
        """,
        (symbol_id, repo_id, file_id),
    ).fetchone()
    if row is None:
        raise AppError(
            "That symbol does not belong to the selected file.",
            code="impact_symbol_not_found",
            status_code=404,
        )
    return row


def _symbols_for_file(
    connection: sqlite3.Connection, repo_id: int, file_id: int
) -> tuple[list[dict[str, Any]], int]:
    total_row = connection.execute(
        "SELECT COUNT(*) AS count FROM symbols WHERE repo_id = ? AND file_id = ?",
        (repo_id, file_id),
    ).fetchone()
    rows = connection.execute(
        """
        SELECT id, repo_id, file_id, name, qualname, kind, start_line, end_line,
               signature, is_exported, visibility
        FROM symbols
        WHERE repo_id = ? AND file_id = ?
        ORDER BY start_line, start_col, id
        LIMIT ?
        """,
        (repo_id, file_id, _MAX_SYMBOLS),
    ).fetchall()
    return (
        [
            {
                "id": int(row["id"]),
                "repo_id": int(row["repo_id"]),
                "file_id": int(row["file_id"]),
                "name": row["name"],
                "qualname": row["qualname"],
                "kind": row["kind"],
                "start_line": int(row["start_line"]),
                "end_line": int(row["end_line"]),
                "signature": row["signature"],
                "is_exported": bool(row["is_exported"]),
                "visibility": row["visibility"],
            }
            for row in rows
        ],
        int(total_row["count"]) if total_row is not None else 0,
    )


def _ambiguous_symbol_names(
    connection: sqlite3.Connection, repo_id: int, file_id: int
) -> dict[str, int]:
    rows = connection.execute(
        """
        SELECT name, COUNT(*) AS count
        FROM symbols
        WHERE repo_id = ? AND file_id = ?
        GROUP BY name
        HAVING COUNT(*) > 1
        """,
        (repo_id, file_id),
    ).fetchall()
    return {str(row["name"]): int(row["count"]) for row in rows}


def _cycle_info(
    view: RepositoryGraph, selected_ids: set[int]
) -> tuple[list[list[str]], set[int]]:
    if not selected_ids:
        return [], set()
    subgraph = view.graph.subgraph(selected_ids)
    groups: list[list[str]] = []
    cycle_ids: set[int] = set()
    for component in nx.strongly_connected_components(subgraph):
        members = sorted(component)
        has_self_loop = any(subgraph.has_edge(node_id, node_id) for node_id in members)
        if len(members) > 1 or has_self_loop:
            cycle_ids.update(members)
            groups.append(sorted(str(view.nodes[node_id]["path"]) for node_id in members))
    groups.sort(key=lambda group: (group[0] if group else "", len(group)))
    return groups, cycle_ids


def _score(
    *,
    depth: int,
    import_count: int,
    imported_names: list[str],
    verified: bool,
    is_test: bool,
    symbol_match: bool,
    symbol_ambiguous: bool,
    dependent_files: int,
) -> tuple[int, list[str]]:
    direct = depth == 1
    factor_value = 70 if direct else max(20, 60 - (depth - 1) * 10)
    factors = [
        (
            "Direct dependent (+70)"
            if direct
            else f"Indirect dependency at depth {depth} (+{factor_value})"
        )
    ]
    score = factor_value

    if imported_names:
        points = min(12, len(imported_names) * 4)
        score += points
        factors.append(f"{len(imported_names)} named import(s) (+{points})")
    if import_count and not imported_names:
        score += 2
        factors.append("Module-level import (+2)")
    if verified:
        score += 5
        factors.append("Verified import resolution (+5)")
    if symbol_match:
        score += 15
        factors.append("Imports the selected symbol name (+15)")
    if symbol_ambiguous:
        factors.append("Ambiguous symbol-name match (+0)")
    if is_test:
        score += 10
        factors.append("Test path or filename heuristic (+10)")
    if dependent_files > 0:
        points = min(10, dependent_files)
        score += points
        factors.append(f"{dependent_files} file(s) directly import this file (+{points})")

    if score > 100:
        factors.append(f"Score cap applied: {score} → 100")
        return 100, factors
    return score, factors


def _dependency_chain(
    view: RepositoryGraph, parents: dict[int, int | None], node_id: int
) -> list[str]:
    chain: list[str] = []
    current: int | None = node_id
    while current is not None:
        chain.append(str(view.nodes[current]["path"]))
        current = parents.get(current)
    chain.reverse()
    return chain


def _impact_node(
    view: RepositoryGraph,
    *,
    node_id: int,
    depth: int,
    parent_id: int | None,
    parents: dict[int, int | None],
    selected_symbol: dict[str, Any] | None,
    selected_symbol_ambiguous: bool,
    selected_symbol_duplicate_count: int,
    in_cycle: bool,
) -> dict[str, Any]:
    payload = node_payload(view, node_id)
    imports = view.edge_imports.get((node_id, parent_id), []) if parent_id is not None else []
    imported_names = sorted(
        {
            str(item["imported_name"])
            for item in imports
            if item.get("imported_name")
        }
    )
    selected_name = str(selected_symbol["name"]) if selected_symbol else None
    name_matches = bool(
        depth == 1
        and selected_name
        and any(
            imported_name == selected_name
            or imported_name.split(".")[-1] == selected_name
            for imported_name in imported_names
        )
    )
    symbol_match = bool(name_matches and not selected_symbol_ambiguous)
    symbol_match_ambiguous = bool(name_matches and selected_symbol_ambiguous)
    is_test = _is_test_path(str(payload["path"]))
    verified = bool(imports) and all(
        item.get("confidence") == "verified" for item in imports
    )
    dependent_files = int(view.graph.in_degree(node_id))
    score, score_factors = _score(
        depth=depth,
        import_count=len(imports),
        imported_names=imported_names,
        verified=verified,
        is_test=is_test,
        symbol_match=symbol_match,
        symbol_ambiguous=symbol_match_ambiguous,
        dependent_files=dependent_files,
    )
    test_reasons: list[str] = []
    if is_test:
        test_reasons.append("Path or filename matches a test discovery heuristic")
        test_reasons.append(
            "Directly imports the analyzed file"
            if depth == 1
            else f"Reached through {depth} reverse import step(s)"
        )
        if symbol_match:
            test_reasons.append("Import name uniquely matches the selected symbol")
        elif symbol_match_ambiguous:
            test_reasons.append("Import name matches an ambiguous selected symbol name")

    payload.update(
        {
            "depth": depth,
            "direct": depth == 1,
            "is_test": is_test,
            "score": score,
            "score_factors": score_factors,
            "dependency_chain": _dependency_chain(view, parents, node_id),
            "dependency_target": (
                str(view.nodes[parent_id]["path"]) if parent_id is not None else None
            ),
            "dependency_imports": imports,
            "imported_names": imported_names,
            "symbol_match": symbol_match,
            "symbol_match_ambiguous": symbol_match_ambiguous,
            "symbol_match_reason": (
                (
                    f"Import name matches {selected_symbol_duplicate_count} symbols "
                    "with this name in the selected file; binding is ambiguous"
                )
                if symbol_match_ambiguous
                else (
                    "Import declaration name uniquely matches the selected symbol"
                    if symbol_match
                    else None
                )
            ),
            "relationship": (
                "direct_symbol_name_ambiguous"
                if symbol_match_ambiguous
                else (
                    "direct_symbol_name_import"
                    if symbol_match
                    else ("direct_file_import" if depth == 1 else "indirect_file_import")
                )
            ),
            "test_reasons": test_reasons,
            "in_cycle": in_cycle,
        }
    )
    return payload


def analyze_impact(
    connection: sqlite3.Connection,
    repo_id: int,
    *,
    path: str,
    symbol_id: int | None,
    limits: ImpactLimits,
) -> dict[str, Any]:
    view = get_repository_graph(connection, repo_id)
    seed = _node_for_path(view, path)
    seed_row = connection.execute(
        "SELECT id, rel_path FROM files WHERE id = ? AND repo_id = ?",
        (seed, repo_id),
    ).fetchone()
    if seed_row is None:
        raise AppError(
            "That file is not part of the indexed repository.",
            code="impact_file_not_found",
            status_code=404,
        )

    symbols, symbols_total = _symbols_for_file(connection, repo_id, seed)
    ambiguous_names = _ambiguous_symbol_names(connection, repo_id, seed)
    selected_symbol = (
        _symbol_row(connection, repo_id, seed, symbol_id)
        if symbol_id is not None
        else None
    )
    selected_symbol_payload = (
        {
            "id": int(selected_symbol["id"]),
            "repo_id": int(selected_symbol["repo_id"]),
            "file_id": int(selected_symbol["file_id"]),
            "name": selected_symbol["name"],
            "qualname": selected_symbol["qualname"],
            "kind": selected_symbol["kind"],
            "start_line": int(selected_symbol["start_line"]),
            "end_line": int(selected_symbol["end_line"]),
            "signature": selected_symbol["signature"],
            "is_exported": bool(selected_symbol["is_exported"]),
            "visibility": selected_symbol["visibility"],
        }
        if selected_symbol is not None
        else None
    )
    selected_symbol_name = (
        str(selected_symbol_payload["name"]) if selected_symbol_payload is not None else None
    )
    selected_symbol_ambiguous = bool(
        selected_symbol_name and selected_symbol_name in ambiguous_names
    )
    selected_symbol_duplicate_count = (
        ambiguous_names.get(selected_symbol_name, 1) if selected_symbol_name else 0
    )

    reverse = view.graph.reverse(copy=False)
    depths: dict[int, int] = {seed: 0}
    parents: dict[int, int | None] = {seed: None}
    retained: list[int] = [seed]
    discovered: list[int] = [seed]
    queue: deque[int] = deque([seed])
    discovery_limit = min(_MAX_DISCOVERY_NODES, max(100, limits.max_nodes * 10))
    truncated = False
    discovery_truncated = False

    while queue:
        current = queue.popleft()
        if depths[current] >= limits.max_depth:
            continue
        neighbours = sorted(reverse.successors(current), key=lambda node_id: _path_key(view, node_id))
        for candidate in neighbours:
            if candidate in depths:
                continue
            if len(discovered) >= discovery_limit:
                truncated = True
                discovery_truncated = True
                break
            depths[candidate] = depths[current] + 1
            parents[candidate] = current
            discovered.append(candidate)
            if len(retained) < limits.max_nodes:
                retained.append(candidate)
            else:
                truncated = True
            queue.append(candidate)
        if discovery_truncated:
            break

    selected_ids = set(retained)
    cycle_groups, cycle_ids = _cycle_info(view, selected_ids)
    affected_ids = retained[1:]
    affected = [
        _impact_node(
            view,
            node_id=node_id,
            depth=depths[node_id],
            parent_id=parents[node_id],
            parents=parents,
            selected_symbol=selected_symbol_payload,
            selected_symbol_ambiguous=selected_symbol_ambiguous,
            selected_symbol_duplicate_count=selected_symbol_duplicate_count,
            in_cycle=node_id in cycle_ids,
        )
        for node_id in affected_ids
    ]
    affected.sort(
        key=lambda item: (
            int(item["depth"]),
            -int(item["score"]),
            str(item["path"]).casefold(),
            int(item["id"]),
        )
    )
    direct = [item for item in affected if item["depth"] == 1]
    indirect = [item for item in affected if item["depth"] > 1]
    tests = [item for item in affected if item["is_test"]]
    direct_available = sum(
        1 for source in view.graph.predecessors(seed) if source != seed
    )
    if len(direct) < direct_available:
        truncated = True

    propagation_pairs = {
        (node_id, parents[node_id])
        for node_id in affected_ids
        if parents[node_id] is not None
    }
    edge_pairs = [
        (source, target)
        for source, target in view.graph.subgraph(selected_ids).edges
    ]
    edge_pairs.sort(
        key=lambda pair: (
            str(view.nodes[pair[0]]["path"]).casefold(),
            str(view.nodes[pair[1]]["path"]).casefold(),
            pair[0],
            pair[1],
        )
    )
    edges_limited = len(edge_pairs) > limits.max_edges
    edge_pairs = edge_pairs[: limits.max_edges]

    seed_payload = node_payload(view, seed)
    seed_payload.update(
        {
            "depth": 0,
            "direct": False,
            "is_test": _is_test_path(str(seed_payload["path"])),
            "score": 0,
            "score_factors": [],
            "dependency_chain": [str(seed_payload["path"])],
            "dependency_target": None,
            "dependency_imports": [],
            "imported_names": [],
            "symbol_match": False,
            "symbol_match_ambiguous": False,
            "symbol_match_reason": None,
            "relationship": "selected_file",
            "test_reasons": [],
            "in_cycle": seed in cycle_ids,
        }
    )

    symbol_related_count = sum(1 for item in direct if item["symbol_match"])
    ambiguous_symbol_match_count = sum(
        1 for item in direct if item["symbol_match_ambiguous"]
    )
    max_depth_reached = max(depths.values(), default=0)
    limitations = [
        "Impact uses resolved local import declarations only. External, unresolved and ambiguous declarations are excluded.",
        "Static imports are not runtime calls. A dependency chain does not prove that runtime behavior or data flows through every file.",
        "Symbol-level matches compare import declaration names with AST symbol names; they are not a call graph or binding proof.",
        "When multiple symbols in the selected file share a name, import-name matches are reported as ambiguous and receive no unique-match score bonus.",
        "Test candidates are path, filename and reverse-dependency heuristics. They are not evidence that a test executes the changed code.",
        "Counts are returned counts. When traversal is bounded, total discovered files may be larger and are reported separately.",
        "Displayed edges include both reverse propagation edges and other resolved dependency context; not every edge proves an impact path.",
    ]
    meta = {
        "depth": limits.max_depth,
        "max_depth": limits.max_depth,
        "max_nodes": limits.max_nodes,
        "max_edges": limits.max_edges,
        "returned_nodes": len(retained),
        "discovered_nodes": len(discovered),
        "returned_edges": len(edge_pairs),
        "direct_available": direct_available,
        "limited": truncated or edges_limited,
        "truncated_nodes": truncated,
        "truncated_edges": edges_limited,
        "discovery_truncated": discovery_truncated,
        "suggestion": (
            "Increase the depth or node limit, or choose a more specific file, to inspect more of the dependency closure."
            if truncated or edges_limited
            else None
        ),
    }
    return {
        "repo_id": repo_id,
        "generation": view.generation,
        "path": str(seed_payload["path"]),
        "seed": seed_payload,
        "symbols": symbols,
        "symbols_total": symbols_total,
        "selected_symbol": selected_symbol_payload,
        "selected_symbol_ambiguous": selected_symbol_ambiguous,
        "selected_symbol_duplicate_count": selected_symbol_duplicate_count,
        "summary": {
            "direct_count": len(direct),
            "indirect_count": len(indirect),
            "affected_count": len(affected),
            "affected_total": len(discovered) - 1,
            "direct_available": direct_available,
            "test_count": len(tests),
            "symbol_related_count": symbol_related_count,
            "ambiguous_symbol_match_count": ambiguous_symbol_match_count,
            "max_depth_reached": max_depth_reached,
            "cycle_detected": bool(cycle_groups),
            "truncated": truncated or edges_limited,
            "partial": truncated or edges_limited,
            "ranking_note": "Scores order affected files by explainable dependency signals; they are not probabilities.",
        },
        "direct_dependents": direct,
        "indirect_dependents": indirect,
        "test_candidates": tests,
        "nodes": [seed_payload, *affected],
        "edges": [
            {
                **edge_payload(view, source, target),
                "impact_role": (
                    "propagation"
                    if (source, target) in propagation_pairs
                    else "context"
                ),
            }
            for source, target in edge_pairs
        ],
        "cycle_groups": cycle_groups,
        "limitations": limitations,
        "meta": meta,
    }
