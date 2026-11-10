"""Bounded cache for computed repository graphs.

Keyed by ``(repo_id, index_generation)`` so a completed scan invalidates the old
view automatically. Graphs are immutable after construction and safe to share.
"""

from __future__ import annotations

import sqlite3
import threading
from collections import OrderedDict

from app.analysis.graph import RepositoryGraph, build_repository_graph
from app.core.errors import AppError

_MAX_CACHED_GRAPHS = 1

_cache: "OrderedDict[tuple[str, int, int], RepositoryGraph]" = OrderedDict()
_lock = threading.Lock()


def _database_file(connection: sqlite3.Connection) -> str:
    row = connection.execute("PRAGMA database_list").fetchone()
    return str(row["file"]) if row is not None and row["file"] else ":memory:"


def get_repository_graph(connection: sqlite3.Connection, repo_id: int) -> RepositoryGraph:
    row = connection.execute(
        "SELECT id, index_generation FROM repos WHERE id = ?", (repo_id,)
    ).fetchone()
    if row is None:
        raise AppError("Repository not found.", code="repository_not_found", status_code=404)

    database = _database_file(connection)
    generation = int(row["index_generation"])
    key = (database, repo_id, generation)

    with _lock:
        cached = _cache.get(key)
        if cached is not None:
            _cache.move_to_end(key)
            return cached

    view = build_repository_graph(connection, repo_id, generation)

    # The index may have completed while the graph was being built; use the
    # newest generation rather than serving a stale snapshot under a fresh key.
    latest = connection.execute(
        "SELECT index_generation FROM repos WHERE id = ?", (repo_id,)
    ).fetchone()
    if latest is not None and int(latest["index_generation"]) != generation:
        generation = int(latest["index_generation"])
        key = (database, repo_id, generation)
        view = build_repository_graph(connection, repo_id, generation)

    with _lock:
        _cache[key] = view
        _cache.move_to_end(key)
        while len(_cache) > _MAX_CACHED_GRAPHS:
            _cache.popitem(last=False)

    return view


def invalidate_repository(repo_id: int) -> None:
    with _lock:
        for key in [key for key in _cache if key[1] == repo_id]:
            del _cache[key]
