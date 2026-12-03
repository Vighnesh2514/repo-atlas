"""Read models for the function-level call graph and call impact."""

from __future__ import annotations

import sqlite3
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal

from app.core.errors import AppError
from app.services.repos import get_repository_row

_CALLABLE = ("function", "method")
_MAX_LIST = 200
_MAX_DEPTH = 8
_MAX_NODES = 400
_MAX_EDGES = 800

_FUNCTION_COLUMNS = """
    s.id, s.repo_id, s.file_id, f.rel_path AS file_path,
    s.name, s.qualname, s.kind, s.start_line, s.end_line,
    s.signature, s.is_exported, s.visibility, s.language
"""


def _function_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "repo_id": int(row["repo_id"]),
        "file_id": int(row["file_id"]),
        "file_path": str(row["file_path"]),
        "name": str(row["name"]),
        "qualname": str(row["qualname"]),
        "kind": str(row["kind"]),
        "start_line": int(row["start_line"]),
        "end_line": int(row["end_line"]),
        "signature": row["signature"],
        "is_exported": bool(row["is_exported"]),
        "visibility": row["visibility"],
        "language": row["language"],
        "outgoing_calls": int(row["outgoing_calls"] or 0),
        "incoming_calls": int(row["incoming_calls"] or 0),
        "unresolved_calls": int(row["unresolved_calls"] or 0),
    }


def list_functions(
    connection: sqlite3.Connection,
    repo_id: int,
    *,
    query: str | None = None,
    path: str | None = None,
    kind: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    repo = get_repository_row(connection, repo_id)
    clauses = ["s.repo_id = ?", "s.kind IN ('function', 'method')"]
    params: list[object] = [repo_id]
    if path:
        clauses.append("f.rel_path = ?")
        params.append(path.replace("\\", "/"))
    if kind in _CALLABLE:
        clauses.append("s.kind = ?")
        params.append(kind)
    needle = query.strip() if query and query.strip() else None
    if needle:
        pattern = f"%{needle.replace('%', '\\%').replace('_', '\\_')}%"
        clauses.append(
            "(s.name LIKE ? ESCAPE '\\' OR s.qualname LIKE ? ESCAPE '\\' "
            "OR f.rel_path LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern, pattern, pattern])
    where = " AND ".join(clauses)

    total = connection.execute(
        f"""
        SELECT COUNT(*) FROM symbols s JOIN files f ON f.id = s.file_id
        WHERE {where}
        """,
        params,
    ).fetchone()[0]
    rows = connection.execute(
        f"""
        SELECT {_FUNCTION_COLUMNS},
            (SELECT COUNT(*) FROM edges e WHERE e.repo_id = s.repo_id
             AND e.kind = 'calls' AND e.src_symbol_id = s.id
             AND e.status = 'resolved') AS outgoing_calls,
            (SELECT COUNT(*) FROM edges e WHERE e.repo_id = s.repo_id
             AND e.kind = 'calls' AND e.dst_symbol_id = s.id
             AND e.status = 'resolved') AS incoming_calls,
            (SELECT COUNT(*) FROM edges e WHERE e.repo_id = s.repo_id
             AND e.kind = 'calls' AND e.src_symbol_id = s.id
             AND e.status <> 'resolved') AS unresolved_calls
        FROM symbols s JOIN files f ON f.id = s.file_id
        WHERE {where}
        ORDER BY
            CASE
                WHEN ? IS NOT NULL AND s.name = ? THEN 0
                WHEN ? IS NOT NULL AND s.name LIKE ? THEN 1
                ELSE 2
            END,
            f.rel_path COLLATE NOCASE, s.start_line, s.id
        LIMIT ? OFFSET ?
        """,
        [
            *params,
            needle,
            needle,
            needle,
            f"{needle}%" if needle else None,
            min(max(limit, 1), _MAX_LIST),
            max(offset, 0),
        ],
    ).fetchall()
    return {
        "repo_id": repo_id,
        "generation": int(repo["index_generation"]),
        "total": int(total),
        "limit": min(max(limit, 1), _MAX_LIST),
        "offset": max(offset, 0),
        "functions": [_function_payload(row) for row in rows],
    }


def get_function(
    connection: sqlite3.Connection, repo_id: int, symbol_id: int
) -> dict[str, Any]:
    repo = get_repository_row(connection, repo_id)
    row = _function_row(connection, repo_id, symbol_id)
    if row is None:
        raise AppError(
            "Function not found in this repository.",
            code="function_not_found",
            status_code=404,
        )
    payload = _function_payload(row)
    file_row = connection.execute(
        "SELECT dir_path, ext, size_bytes, parse_status, line_count FROM files WHERE id = ?",
        (payload["file_id"],),
    ).fetchone()
    file_payload = (
        {
            "dir_path": file_row["dir_path"],
            "extension": file_row["ext"],
            "size_bytes": int(file_row["size_bytes"]),
            "parse_status": file_row["parse_status"],
            "line_count": int(file_row["line_count"]),
        }
        if file_row is not None
        else None
    )
    return {
        "repo_id": repo_id,
        "generation": int(repo["index_generation"]),
        "function": payload,
        "file": file_payload,
    }


def _function_row(
    connection: sqlite3.Connection, repo_id: int, symbol_id: int
) -> sqlite3.Row | None:
    return connection.execute(
        f"""
        SELECT {_FUNCTION_COLUMNS},
            (SELECT COUNT(*) FROM edges e WHERE e.repo_id = s.repo_id
             AND e.kind = 'calls' AND e.src_symbol_id = s.id
             AND e.status = 'resolved') AS outgoing_calls,
            (SELECT COUNT(*) FROM edges e WHERE e.repo_id = s.repo_id
             AND e.kind = 'calls' AND e.dst_symbol_id = s.id
             AND e.status = 'resolved') AS incoming_calls,
            (SELECT COUNT(*) FROM edges e WHERE e.repo_id = s.repo_id
             AND e.kind = 'calls' AND e.src_symbol_id = s.id
             AND e.status <> 'resolved') AS unresolved_calls
        FROM symbols s JOIN files f ON f.id = s.file_id
        WHERE s.repo_id = ? AND s.id = ? AND s.kind IN ('function', 'method', 'class')
        """,
        (repo_id, symbol_id),
    ).fetchone()


@dataclass(frozen=True, slots=True)
class GraphLimits:
    depth: int = 1
    direction: Literal["both", "incoming", "outgoing"] = "both"
    max_nodes: int = 100
    max_edges: int = 300


def function_graph(
    connection: sqlite3.Connection,
    repo_id: int,
    symbol_id: int,
    *,
    limits: GraphLimits,
) -> dict[str, Any]:
    repo = get_repository_row(connection, repo_id)
    seed_row = _function_row(connection, repo_id, symbol_id)
    if seed_row is None:
        raise AppError(
            "Function not found in this repository.",
            code="function_not_found",
            status_code=404,
        )

    depth_limit = min(max(limits.depth, 1), _MAX_DEPTH)
    node_limit = min(max(limits.max_nodes, 1), _MAX_NODES)
    edge_limit = min(max(limits.max_edges, 1), _MAX_EDGES)

    depths: dict[int, int] = {symbol_id: 0}
    queue: deque[int] = deque([symbol_id])
    edges: list[dict[str, Any]] = []
    seen_edges: set[int] = set()
    unresolved: list[dict[str, Any]] = []
    omitted_nodes = 0
    omitted_edges = 0

    while queue:
        current = queue.popleft()
        current_depth = depths[current]
        if current_depth >= depth_limit:
            continue
        outgoing = limits.direction in {"both", "outgoing"}
        incoming = limits.direction in {"both", "incoming"}
        connection_rows = _call_rows(
            connection, repo_id, current, outgoing=outgoing, incoming=incoming
        )
        for row in connection_rows:
            edge_id = int(row["id"])
            if edge_id in seen_edges:
                continue
            if limits.direction == "outgoing" and int(row["source_symbol_id"]) != current:
                continue
            if limits.direction == "incoming" and int(row["target_symbol_id"]) != current:
                continue
            seen_edges.add(edge_id)
            other = (
                int(row["target_symbol_id"])
                if int(row["source_symbol_id"]) == current
                else int(row["source_symbol_id"])
            )
            if other not in depths:
                if len(depths) >= node_limit:
                    omitted_nodes += 1
                    continue
                depths[other] = current_depth + 1
                queue.append(other)
            if len(edges) >= edge_limit:
                omitted_edges += 1
                continue
            edges.append(_edge_payload(row))

    # Unresolved outgoing call sites are useful even though they are not edges
    # in the resolved graph. Include them for every returned node, bounded so a
    # dense dynamic repository cannot produce an unbounded response.
    for node_id in list(depths):
        if len(unresolved) >= 400:
            omitted_edges += 1
            break
        rows = connection.execute(
            """
            SELECT e.id, e.line, e.col, e.target_specifier, e.imported_name,
                   e.reason, e.resolution, e.status, e.confidence,
                   s.id AS source_symbol_id, s.qualname AS source_qualname,
                   f.rel_path AS source_path
            FROM edges e
            JOIN symbols s ON s.id = e.src_symbol_id
            JOIN files f ON f.id = e.src_file_id
            WHERE e.repo_id = ? AND e.kind = 'calls'
              AND e.src_symbol_id = ? AND e.status <> 'resolved'
            ORDER BY e.line, e.col, e.id
            LIMIT 100
            """,
            (repo_id, node_id),
        ).fetchall()
        for row in rows[: 400 - len(unresolved)]:
            unresolved.append(
                {
                    "id": int(row["id"]),
                    "source_symbol_id": int(row["source_symbol_id"]),
                    "source_qualname": row["source_qualname"],
                    "source_path": row["source_path"],
                    "callee": row["target_specifier"],
                    "callee_name": row["imported_name"],
                    "line": int(row["line"]),
                    "col": int(row["col"]),
                    "status": row["status"],
                    "confidence": row["confidence"],
                    "resolution": row["resolution"],
                    "reason": row["reason"],
                }
            )

    nodes = [
        _node_payload(connection, repo_id, node_id, depth)
        for node_id, depth in sorted(depths.items(), key=lambda item: (item[1], item[0]))
    ]
    return {
        "repo_id": repo_id,
        "generation": int(repo["index_generation"]),
        "seed_symbol_id": symbol_id,
        "depth": depth_limit,
        "direction": limits.direction,
        "nodes": [node for node in nodes if node is not None],
        "edges": edges,
        "unresolved_calls": unresolved,
        "meta": {
            "returned_nodes": len(nodes),
            "returned_edges": len(edges),
            "omitted_nodes": omitted_nodes,
            "omitted_edges": omitted_edges,
            "node_limit": node_limit,
            "edge_limit": edge_limit,
            "depth": depth_limit,
            "direction": limits.direction,
            "limited": omitted_nodes > 0 or omitted_edges > 0,
            "suggestion": (
                "Increase the depth/node/edge limit or choose a more specific function."
                if omitted_nodes or omitted_edges
                else None
            ),
        },
    }


def _call_rows(
    connection: sqlite3.Connection,
    repo_id: int,
    symbol_id: int,
    *,
    outgoing: bool,
    incoming: bool,
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    params: list[object] = [repo_id]
    if outgoing:
        clauses.append("e.src_symbol_id = ?")
        params.append(symbol_id)
    if incoming:
        clauses.append("e.dst_symbol_id = ?")
        params.append(symbol_id)
    if not clauses:
        return []
    return connection.execute(
        f"""
        SELECT e.id, e.src_symbol_id AS source_symbol_id,
               e.dst_symbol_id AS target_symbol_id,
               e.line, e.col, e.target_specifier, e.imported_name,
               e.status, e.confidence, e.resolution, e.reason,
               src.qualname AS source_qualname, src.name AS source_name,
               dst.qualname AS target_qualname, dst.name AS target_name,
               sf.rel_path AS source_path, df.rel_path AS target_path
        FROM edges e
        JOIN symbols src ON src.id = e.src_symbol_id
        JOIN files sf ON sf.id = e.src_file_id
        JOIN symbols dst ON dst.id = e.dst_symbol_id
        JOIN files df ON df.id = e.dst_file_id
        WHERE e.repo_id = ? AND e.kind = 'calls' AND e.status = 'resolved'
          AND ({' OR '.join(clauses)})
        ORDER BY e.line, e.col, e.id
        """,
        params,
    ).fetchall()


def _edge_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "source_symbol_id": int(row["source_symbol_id"]),
        "target_symbol_id": int(row["target_symbol_id"]),
        "source_qualname": row["source_qualname"],
        "target_qualname": row["target_qualname"],
        "source_name": row["source_name"],
        "target_name": row["target_name"],
        "source_path": row["source_path"],
        "target_path": row["target_path"],
        "line": int(row["line"]),
        "col": int(row["col"]),
        "callee": row["target_specifier"],
        "status": row["status"],
        "confidence": row["confidence"],
        "resolution": row["resolution"],
        "reason": row["reason"],
    }


def _node_payload(
    connection: sqlite3.Connection, repo_id: int, symbol_id: int, depth: int
) -> dict[str, Any] | None:
    row = _function_row(connection, repo_id, symbol_id)
    if row is None:
        return None
    payload = _function_payload(row)
    payload["depth"] = depth
    return payload


def function_impact(
    connection: sqlite3.Connection,
    repo_id: int,
    symbol_id: int,
    *,
    depth: int = 5,
    max_nodes: int = 200,
) -> dict[str, Any]:
    repo = get_repository_row(connection, repo_id)
    seed_row = _function_row(connection, repo_id, symbol_id)
    if seed_row is None:
        raise AppError(
            "Function not found in this repository.",
            code="function_not_found",
            status_code=404,
        )
    depth_limit = min(max(depth, 1), 10)
    node_limit = min(max(max_nodes, 1), 500)

    depths: dict[int, int] = {symbol_id: 0}
    parent: dict[int, int | None] = {symbol_id: None}
    via: dict[int, sqlite3.Row] = {}
    queue: deque[int] = deque([symbol_id])
    discovered = 0

    while queue:
        current = queue.popleft()
        current_depth = depths[current]
        if current_depth >= depth_limit:
            continue
        rows = connection.execute(
            """
            SELECT e.id, e.src_symbol_id AS source_symbol_id,
                   e.line, e.col, e.target_specifier, e.confidence,
                   e.resolution, e.reason,
                   src.qualname AS source_qualname, src.name AS source_name,
                   sf.rel_path AS source_path, sf.id AS source_file_id
            FROM edges e
            JOIN symbols src ON src.id = e.src_symbol_id
            JOIN files sf ON sf.id = e.src_file_id
            WHERE e.repo_id = ? AND e.kind = 'calls' AND e.status = 'resolved'
              AND e.dst_symbol_id = ?
            ORDER BY sf.rel_path, e.line, e.id
            """,
            (repo_id, current),
        ).fetchall()
        for row in rows:
            caller = int(row["source_symbol_id"])
            if caller in depths:
                continue
            discovered += 1
            if len(depths) >= node_limit:
                continue
            depths[caller] = current_depth + 1
            parent[caller] = current
            via[caller] = row
            queue.append(caller)

    affected: list[dict[str, Any]] = []
    for caller, caller_depth in sorted(
        ((key, value) for key, value in depths.items() if key != symbol_id),
        key=lambda item: (item[1], item[0]),
    ):
        row = _function_row(connection, repo_id, caller)
        if row is None:
            continue
        payload = _function_payload(row)
        link = via.get(caller)
        chain: list[str] = []
        cursor: int | None = caller
        while cursor is not None:
            item = _function_row(connection, repo_id, cursor)
            chain.append(f"{item['file_path']}:{item['qualname']}" if item else str(cursor))
            cursor = parent.get(cursor)
        chain.reverse()
        payload.update(
            {
                "depth": caller_depth,
                "direct": caller_depth == 1,
                "dependency_chain": chain,
                "call_site": (
                    {
                        "line": int(link["line"]),
                        "col": int(link["col"]),
                        "callee": link["target_specifier"],
                        "confidence": link["confidence"],
                        "resolution": link["resolution"],
                    }
                    if link is not None
                    else None
                ),
                "explanation": (
                    f"Directly calls {seed_row['qualname']} at "
                    f"{link['source_path']}:{link['line']}."
                    if caller_depth == 1 and link is not None
                    else f"Reached through {caller_depth} reverse call step(s); "
                    "this is potential static impact, not proof of runtime execution."
                ),
                "relationship": "direct_caller" if caller_depth == 1 else "transitive_caller",
            }
        )
        affected.append(payload)

    affected_files = sorted({str(item["file_path"]) for item in affected})
    return {
        "repo_id": repo_id,
        "generation": int(repo["index_generation"]),
        "seed": _function_payload(seed_row),
        "depth": depth_limit,
        "summary": {
            "direct_count": sum(1 for item in affected if item["direct"]),
            "transitive_count": sum(1 for item in affected if not item["direct"]),
            "affected_count": len(affected),
            "affected_total": discovered,
            "affected_files": len(affected_files),
            "max_depth_reached": max(depths.values(), default=0),
            "truncated": discovered > len(affected),
        },
        "affected_functions": affected,
        "affected_files": affected_files,
        "limitations": [
            "Call impact follows resolved static call edges only; unresolved calls are excluded.",
            "A call edge indicates potential impact, not proof that runtime execution reaches the function.",
            "Dynamic dispatch, reflection, callbacks, monkey-patching and runtime-generated calls cannot always be resolved.",
        ],
    }
