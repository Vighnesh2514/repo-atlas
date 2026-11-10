"""In-memory dependency graph computed from SQLite intelligence.

SQLite remains the source of truth. This module builds a NetworkX ``DiGraph`` of
resolved file-to-file imports, computes degrees/statistics, and serialises
bounded, filterable views for the API. Unresolved, external and ambiguous
declarations are retained as metadata and counters, never as drawn edges.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

import networkx as nx

from app.core.errors import AppError
from app.core.paths import normalize_relative_path, relative_to_posix

_IMPORT_KINDS = ("imports", "re_exports")
_STATUS_COUNTER = {
    "external": "external_imports",
    "unresolved": "unresolved_imports",
    "ambiguous": "ambiguous_imports",
}


@dataclass(slots=True)
class RepositoryGraph:
    repo_id: int
    generation: int
    graph: nx.DiGraph
    nodes: dict[int, dict[str, Any]]
    edge_imports: dict[tuple[int, int], list[dict[str, Any]]]
    non_resolved: dict[int, list[dict[str, Any]]]
    status_totals: dict[str, int]
    languages: dict[str, int]
    directories: dict[str, int]


@dataclass(frozen=True, slots=True)
class GraphFilters:
    directory: str = ""
    language: str | None = None
    extension: str | None = None
    query: str | None = None
    include_isolated: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "directory": self.directory,
            "language": self.language,
            "extension": self.extension,
            "query": self.query,
            "include_isolated": self.include_isolated,
        }


@dataclass(slots=True)
class GraphLimits:
    max_nodes: int = 150
    max_edges: int = 300


def normalize_extension(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip().lower()
    if not value:
        return None
    if not value.startswith("."):
        value = f".{value}"
    return value


def normalize_directory_filter(raw: str | None) -> str:
    if raw is None:
        return ""
    value = raw.strip()
    if value == ".":
        return "."
    if value in {"", "/"}:
        return ""
    return relative_to_posix(normalize_relative_path(raw, allow_empty=True))


# --------------------------------------------------------------------- build


def build_repository_graph(
    connection: sqlite3.Connection, repo_id: int, generation: int
) -> RepositoryGraph:
    node_rows = connection.execute(
        """
        SELECT id, name, rel_path, dir_path, ext, language, symbol_count,
               import_count, parse_status, size_bytes
        FROM files
        WHERE repo_id = ?
        ORDER BY rel_path COLLATE NOCASE
        """,
        (repo_id,),
    ).fetchall()

    nodes: dict[int, dict[str, Any]] = {}
    graph = nx.DiGraph()
    languages: Counter[str] = Counter()
    directories: Counter[str] = Counter()

    for row in node_rows:
        node_id = int(row["id"])
        language = row["language"]
        nodes[node_id] = {
            "id": node_id,
            "name": row["name"],
            "path": row["rel_path"],
            "dir_path": row["dir_path"],
            "extension": row["ext"],
            "language": language,
            "symbol_count": int(row["symbol_count"]),
            "import_count": int(row["import_count"]),
            "parse_status": row["parse_status"],
            "size_bytes": int(row["size_bytes"]),
            "external_imports": 0,
            "unresolved_imports": 0,
            "ambiguous_imports": 0,
        }
        graph.add_node(node_id)
        languages[str(language) if language else "unknown"] += 1
        directories[str(row["dir_path"])] += 1

    edge_rows = connection.execute(
        """
        SELECT id, src_file_id, dst_file_id, kind, target_specifier, imported_name,
               alias, import_type, is_type_only, status, confidence, resolution,
               reason, line
        FROM edges
        WHERE repo_id = ? AND kind IN ('imports', 're_exports')
        ORDER BY src_file_id, line, id
        """,
        (repo_id,),
    ).fetchall()

    edge_imports: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    non_resolved: dict[int, list[dict[str, Any]]] = defaultdict(list)
    status_totals: Counter[str] = Counter()

    for row in edge_rows:
        status = str(row["status"])
        status_totals[status] += 1
        src = int(row["src_file_id"])
        declaration = {
            "module": row["target_specifier"],
            "imported_name": row["imported_name"],
            "alias": row["alias"],
            "import_type": row["import_type"],
            "kind": row["kind"],
            "is_type_only": bool(row["is_type_only"]),
            "line": int(row["line"]),
            "status": status,
            "confidence": row["confidence"],
            "resolution": row["resolution"],
            "reason": row["reason"],
        }

        if status != "resolved" or row["dst_file_id"] is None:
            counter = _STATUS_COUNTER.get(status)
            if counter and src in nodes:
                nodes[src][counter] += 1
            non_resolved[src].append(declaration)
            continue

        dst = int(row["dst_file_id"])
        if dst not in nodes:
            # Defensive: FK should prevent this, but never invent a node.
            if src in nodes:
                nodes[src]["unresolved_imports"] += 1
            non_resolved[src].append({**declaration, "status": "unresolved"})
            continue

        edge_imports[(src, dst)].append(declaration)
        if graph.has_edge(src, dst):
            graph[src][dst]["import_count"] += 1
            graph[src][dst]["verified_count"] += int(declaration["confidence"] == "verified")
        else:
            graph.add_edge(
                src,
                dst,
                import_count=1,
                verified_count=int(declaration["confidence"] == "verified"),
            )

    for (src, dst), imports in edge_imports.items():
        verified = sum(1 for item in imports if item["confidence"] == "verified")
        graph[src][dst]["import_count"] = len(imports)
        graph[src][dst]["verified_count"] = verified
        graph[src][dst]["confidence"] = "verified" if verified == len(imports) else "estimated"

    return RepositoryGraph(
        repo_id=repo_id,
        generation=generation,
        graph=graph,
        nodes=nodes,
        edge_imports=dict(edge_imports),
        non_resolved=dict(non_resolved),
        status_totals=dict(status_totals),
        languages=dict(languages),
        directories=dict(directories),
    )


# ------------------------------------------------------------------- filters


def matched_node_ids(view: RepositoryGraph, filters: GraphFilters) -> list[int]:
    selected: list[int] = []
    query = filters.query.casefold() if filters.query else None
    directory = filters.directory

    for node_id, node in view.nodes.items():
        path = str(node["path"])
        if directory == ".":
            if "/" in path:
                continue
        elif directory and not (path == directory or path.startswith(f"{directory}/")):
            continue
        if filters.language:
            wanted = filters.language.lower()
            actual = str(node["language"] or "").lower()
            if wanted == "unknown":
                if actual:
                    continue
            elif actual != wanted:
                continue
        if filters.extension and str(node["extension"] or "").lower() != filters.extension:
            continue
        if query:
            haystack = f"{node['name']}\n{path}".casefold()
            if query not in haystack:
                continue
        if not filters.include_isolated and view.graph.degree(node_id) == 0:
            continue
        selected.append(node_id)

    return selected


# ------------------------------------------------------------------- payload


def node_payload(view: RepositoryGraph, node_id: int) -> dict[str, Any]:
    node = dict(view.nodes[node_id])
    in_degree = int(view.graph.in_degree(node_id))
    out_degree = int(view.graph.out_degree(node_id))
    node["in_degree"] = in_degree
    node["out_degree"] = out_degree
    node["is_isolated"] = in_degree == 0 and out_degree == 0
    return node


def edge_payload(view: RepositoryGraph, source: int, target: int) -> dict[str, Any]:
    imports = view.edge_imports[(source, target)]
    verified = sum(1 for item in imports if item["confidence"] == "verified")
    return {
        "id": f"e:{source}:{target}",
        "source": source,
        "target": target,
        "source_path": view.nodes[source]["path"],
        "target_path": view.nodes[target]["path"],
        "import_count": len(imports),
        "verified_count": verified,
        "confidence": "verified" if verified == len(imports) else "estimated",
        "status": "resolved",
        "imports": imports,
    }


def _sorted_edges(
    view: RepositoryGraph, node_ids: set[int]
) -> list[tuple[int, int]]:
    edges = [
        (source, target)
        for source, target in view.graph.edges
        if source in node_ids and target in node_ids
    ]
    edges.sort(
        key=lambda pair: (
            -len(view.edge_imports[pair]),
            str(view.nodes[pair[0]]["path"]),
            str(view.nodes[pair[1]]["path"]),
            pair[0],
            pair[1],
        )
    )
    return edges


def _limit_suggestion(node_limit: int, edge_limit: int) -> str:
    return (
        "Results were limited to keep the graph responsive. Narrow by directory, "
        "language, file type or search, or increase max_nodes/max_edges up to the "
        f"server caps (current request: {node_limit} nodes, {edge_limit} edges)."
    )


def overview_payload(
    view: RepositoryGraph,
    filters: GraphFilters,
    limits: GraphLimits,
) -> dict[str, Any]:
    matched = matched_node_ids(view, filters)
    matched_set = set(matched)
    matched_edges = _sorted_edges(view, matched_set)

    ordered = sorted(
        matched,
        key=lambda node_id: (
            -view.graph.degree(node_id),
            str(view.nodes[node_id]["path"]),
            node_id,
        ),
    )
    selected = ordered[: limits.max_nodes]
    selected_set = set(selected)
    available_edges = _sorted_edges(view, selected_set)
    selected_edges = available_edges[: limits.max_edges]

    omitted_nodes = len(matched) - len(selected)
    omitted_edges = len(available_edges) - len(selected_edges)

    return {
        "repo_id": view.repo_id,
        "generation": view.generation,
        "nodes": [node_payload(view, node_id) for node_id in selected],
        "edges": [edge_payload(view, source, target) for source, target in selected_edges],
        "statistics": statistics_payload(view),
        "meta": {
            "total_nodes": len(matched),
            "total_edges": len(matched_edges),
            "returned_nodes": len(selected),
            "returned_edges": len(selected_edges),
            "omitted_nodes": omitted_nodes,
            "omitted_edges": omitted_edges,
            "limited": omitted_nodes > 0 or omitted_edges > 0,
            "node_limit": limits.max_nodes,
            "edge_limit": limits.max_edges,
            "filters": filters.as_dict(),
            "suggestion": _limit_suggestion(limits.max_nodes, limits.max_edges)
            if (omitted_nodes or omitted_edges)
            else None,
        },
    }


def statistics_payload(view: RepositoryGraph) -> dict[str, Any]:
    graph = view.graph
    isolated = sum(1 for node_id in graph.nodes if graph.degree(node_id) == 0)

    components = list(nx.weakly_connected_components(graph)) if graph.number_of_nodes() else []
    largest_component = max((len(component) for component in components), default=0)

    def top_by(degree_view) -> list[dict[str, Any]]:
        ordered = sorted(
            degree_view,
            key=lambda pair: (-pair[1], str(view.nodes[pair[0]]["path"])),
        )[:10]
        return [
            {
                "id": node_id,
                "name": view.nodes[node_id]["name"],
                "path": view.nodes[node_id]["path"],
                "count": int(degree),
            }
            for node_id, degree in ordered
            if degree > 0
        ]

    resolved_imports = sum(
        len(imports) for imports in view.edge_imports.values()
    )

    return {
        "files": graph.number_of_nodes(),
        "resolved_pairs": graph.number_of_edges(),
        "resolved_imports": resolved_imports,
        "isolated_files": isolated,
        "weak_components": len(components),
        "largest_component": largest_component,
        "external_imports": view.status_totals.get("external", 0),
        "unresolved_imports": view.status_totals.get("unresolved", 0),
        "ambiguous_imports": view.status_totals.get("ambiguous", 0),
        "parse_error_files": sum(
            1 for node in view.nodes.values() if node["parse_status"] in {"failed", "partial"}
        ),
        "languages": dict(sorted(view.languages.items(), key=lambda pair: (-pair[1], pair[0]))),
        "directories": dict(
            sorted(
                ((("." if directory == "" else directory), count)
                 for directory, count in view.directories.items()),
                key=lambda pair: (-pair[1], pair[0]),
            )[:200]
        ),
        "top_inbound": top_by(graph.in_degree),
        "top_outbound": top_by(graph.out_degree),
    }


def nodes_page(
    view: RepositoryGraph,
    filters: GraphFilters,
    *,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    matched = matched_node_ids(view, filters)
    matched.sort(key=lambda node_id: (str(view.nodes[node_id]["path"]), node_id))
    page = matched[offset : offset + limit]

    return {
        "repo_id": view.repo_id,
        "generation": view.generation,
        "total": len(matched),
        "limit": limit,
        "offset": offset,
        "nodes": [node_payload(view, node_id) for node_id in page],
        "filters": filters.as_dict(),
    }


def edges_page(
    view: RepositoryGraph,
    filters: GraphFilters,
    *,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    matched = set(matched_node_ids(view, filters))
    edges = _sorted_edges(view, matched)
    page = edges[offset : offset + limit]

    return {
        "repo_id": view.repo_id,
        "generation": view.generation,
        "total": len(edges),
        "limit": limit,
        "offset": offset,
        "status": "resolved",
        "edges": [edge_payload(view, source, target) for source, target in page],
        "filters": filters.as_dict(),
    }


def search_nodes(view: RepositoryGraph, query: str, limit: int) -> dict[str, Any]:
    needle = query.casefold()
    matches = [
        node_id
        for node_id, node in view.nodes.items()
        if needle in str(node["name"]).casefold() or needle in str(node["path"]).casefold()
    ]

    def rank(node_id: int) -> tuple[int, str, int]:
        node = view.nodes[node_id]
        name = str(node["name"]).casefold()
        path = str(node["path"]).casefold()
        if name == needle:
            priority = 0
        elif name.startswith(needle):
            priority = 1
        elif path.startswith(needle):
            priority = 2
        else:
            priority = 3
        return (priority, path, node_id)

    matches.sort(key=rank)
    return {
        "repo_id": view.repo_id,
        "query": query,
        "total": len(matches),
        "nodes": [node_payload(view, node_id) for node_id in matches[:limit]],
    }


def node_details(view: RepositoryGraph, node_id: int) -> dict[str, Any]:
    if node_id not in view.nodes:
        raise AppError(
            "Graph node not found.", code="graph_node_not_found", status_code=404
        )

    def relationship(pair: int, *, incoming: bool) -> dict[str, Any]:
        if incoming:
            source, target = pair, node_id
        else:
            source, target = node_id, pair
        imports = view.edge_imports.get((source, target), [])
        return {
            "node": node_payload(view, pair),
            "import_count": len(imports),
            "imports": imports,
        }

    incoming = [relationship(source, incoming=True) for source in view.graph.predecessors(node_id)]
    outgoing = [relationship(target, incoming=False) for target in view.graph.successors(node_id)]

    incoming.sort(key=lambda item: str(item["node"]["path"]))
    outgoing.sort(key=lambda item: str(item["node"]["path"]))

    payload = node_payload(view, node_id)
    payload.update(
        {
            "incoming": incoming,
            "outgoing": outgoing,
            "incoming_files": [item["node"]["path"] for item in incoming],
            "outgoing_files": [item["node"]["path"] for item in outgoing],
            "non_resolved": view.non_resolved.get(node_id, []),
        }
    )
    return {"repo_id": view.repo_id, "generation": view.generation, "node": payload}


def neighborhood_payload(
    view: RepositoryGraph,
    seed: int,
    *,
    depth: int,
    direction: str,
    limits: GraphLimits,
) -> dict[str, Any]:
    if seed not in view.nodes:
        raise AppError(
            "Graph node not found.", code="graph_node_not_found", status_code=404
        )

    if direction == "inbound":
        source_graph = view.graph.reverse(copy=False)
    elif direction == "outbound":
        source_graph = view.graph
    else:
        source_graph = view.graph.to_undirected(as_view=True)

    distances = nx.single_source_shortest_path_length(source_graph, seed, cutoff=depth)
    candidates = [node_id for node_id in distances if node_id != seed]
    candidates.sort(
        key=lambda node_id: (
            int(distances[node_id]),
            -view.graph.degree(node_id),
            str(view.nodes[node_id]["path"]),
        )
    )

    selected = [seed, *candidates[: max(0, limits.max_nodes - 1)]]
    selected_set = set(selected)
    edges = _sorted_edges(view, selected_set)
    selected_edges = edges[: limits.max_edges]

    return {
        "repo_id": view.repo_id,
        "generation": view.generation,
        "seed": node_payload(view, seed),
        "depth": depth,
        "direction": direction,
        "nodes": [node_payload(view, node_id) for node_id in selected],
        "edges": [edge_payload(view, source, target) for source, target in selected_edges],
        "meta": {
            "total_reachable": len(candidates),
            "returned_nodes": len(selected),
            "returned_edges": len(selected_edges),
            "omitted_nodes": len(candidates) - (len(selected) - 1),
            "omitted_edges": len(edges) - len(selected_edges),
            "limited": len(candidates) > len(selected) - 1 or len(edges) > len(selected_edges),
            "node_limit": limits.max_nodes,
            "edge_limit": limits.max_edges,
            "depth": depth,
            "direction": direction,
            "suggestion": _limit_suggestion(limits.max_nodes, limits.max_edges)
            if len(candidates) > len(selected) - 1 or len(edges) > len(selected_edges)
            else None,
        },
    }
