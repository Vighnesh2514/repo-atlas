"""Function-call extraction, staging and conservative resolution.

Call sites are extracted by the language adapters, stored in a staging-only
table, then resolved once against the final symbol/import state of the scan.
Resolution uses same-file scopes and explicit import bindings only. Dynamic
dispatch, reflection, runtime-generated functions and ambiguous names stay
unresolved rather than becoming guessed edges.

Paths, not staging row ids, identify every endpoint so atomic publication can
map staged calls onto the published files/symbols exactly like import edges.
"""

from __future__ import annotations

import logging
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from app.analysis.resolver import ImportResolver
from app.core.errors import AppError
from app.core.paths import resolve_within_root
from app.indexer.staging import UNSTAGED_SOURCE_ID, ensure_path_reference_table
from app.parsers.base import MAX_CALL_TEXT_CHARS, ParsedCall, ParsedSymbol
from app.parsers.engine import parse_source

logger = logging.getLogger(__name__)

MAX_CALLS_PER_FILE = 10_000
_CALLABLE_KINDS = frozenset({"function", "method", "class"})
_STAGED_EDGE_INSERT = """
    INSERT INTO edges (
        repo_id, src_file_id, dst_file_id, kind, target_specifier, target_kind,
        confidence, resolution, reason, line, col, status, import_type,
        imported_name, alias, is_type_only
    ) VALUES (?, ?, ?, 'calls', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
"""


@dataclass(slots=True)
class CallStats:
    call_sites: int = 0
    resolved: int = 0
    unresolved: int = 0
    ambiguous: int = 0
    reparse_failures: int = 0


@dataclass(frozen=True, slots=True)
class _Symbol:
    path: str
    name: str
    qualname: str
    kind: str
    start_line: int
    is_exported: bool
    parent_qualname: str | None


@dataclass(frozen=True, slots=True)
class _Binding:
    local: str
    module: str
    target_path: str | None
    imported_name: str | None
    import_type: str
    resolution: str
    status: str

    @property
    def usable(self) -> bool:
        return self.status == "resolved" and self.target_path is not None


@dataclass(slots=True)
class _CallSite:
    src_path: str
    caller_qualname: str
    caller_start_line: int
    callee_text: str
    callee_name: str
    qualifier: str | None
    call_type: str
    line: int
    col: int


@dataclass(slots=True)
class _Resolution:
    status: str
    target_path: str | None
    target: _Symbol | None
    confidence: str
    strategy: str
    reason: str | None


def ensure_call_tables(connection: sqlite3.Connection) -> None:
    """Create the staging-only call tables. Never called on the main database."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS staged_call_site (
            id                INTEGER PRIMARY KEY,
            repo_id           INTEGER NOT NULL,
            src_path          TEXT    NOT NULL,
            caller_qualname   TEXT    NOT NULL,
            caller_start_line INTEGER NOT NULL,
            callee_text       TEXT    NOT NULL,
            callee_name       TEXT    NOT NULL,
            qualifier         TEXT,
            call_type         TEXT    NOT NULL,
            line              INTEGER NOT NULL,
            col               INTEGER NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS staged_call_reference (
            edge_id              INTEGER PRIMARY KEY,
            src_symbol_qualname  TEXT    NOT NULL,
            src_symbol_start_line INTEGER NOT NULL,
            dst_symbol_qualname  TEXT,
            dst_symbol_start_line INTEGER
        )
        """
    )


def record_call_sites(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    rel_path: str,
    symbols: list[ParsedSymbol],
    calls: list[ParsedCall],
) -> int:
    if not calls:
        return 0
    rows: list[tuple[object, ...]] = []
    for call in calls[:MAX_CALLS_PER_FILE]:
        if call.caller_index is None or not (0 <= call.caller_index < len(symbols)):
            continue
        caller = symbols[call.caller_index]
        rows.append(
            (
                repo_id,
                rel_path,
                caller.qualname,
                caller.start_line,
                call.callee_text[:MAX_CALL_TEXT_CHARS],
                call.callee_name[:MAX_CALL_TEXT_CHARS],
                call.qualifier[:MAX_CALL_TEXT_CHARS] if call.qualifier else None,
                call.call_type,
                call.line,
                call.col,
            )
        )
    if not rows:
        return 0
    connection.executemany(
        """
        INSERT INTO staged_call_site (
            repo_id, src_path, caller_qualname, caller_start_line,
            callee_text, callee_name, qualifier, call_type, line, col
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return len(rows)


def changed_import_source_paths(
    staged: sqlite3.Connection,
    published: sqlite3.Connection,
    *,
    repo_id: int,
) -> set[str]:
    """Unchanged importers whose resolved import bindings actually changed.

    Re-resolution replays declarations for every unchanged importer when the
    file set or config changes. Most bindings are identical, so only files whose
    staged import signature differs from the published one need their call
    sites rebuilt.
    """
    if (
        staged.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'staged_edge_reference'"
        ).fetchone()
        is None
    ):
        return set()
    staged_rows = staged.execute(
        """
        SELECT r.src_path, e.target_specifier, e.imported_name, e.alias,
               e.import_type, e.status, r.target_path
        FROM edges e
        JOIN staged_edge_reference r ON r.edge_id = e.id
        WHERE e.repo_id = ? AND e.kind IN ('imports', 're_exports')
        """,
        (repo_id,),
    ).fetchall()
    if not staged_rows:
        return set()

    def signature(row) -> tuple[object, ...]:
        return (
            row["target_specifier"],
            row["imported_name"],
            row["alias"],
            row["import_type"],
            row["status"],
            row["target_path"],
        )

    staged_sets: dict[str, set[tuple[object, ...]]] = defaultdict(set)
    for row in staged_rows:
        staged_sets[str(row["src_path"])].add(signature(row))

    placeholders = ",".join("?" for _ in staged_sets)
    published_rows = published.execute(
        f"""
        SELECT src.rel_path AS src_path, e.target_specifier, e.imported_name,
               e.alias, e.import_type, e.status, dst.rel_path AS target_path
        FROM edges e
        JOIN files src ON src.id = e.src_file_id
        LEFT JOIN files dst ON dst.id = e.dst_file_id
        WHERE e.repo_id = ? AND e.kind IN ('imports', 're_exports')
          AND src.rel_path IN ({placeholders})
        """,
        (repo_id, *staged_sets),
    ).fetchall()
    published_sets: dict[str, set[tuple[object, ...]]] = defaultdict(set)
    for row in published_rows:
        published_sets[str(row["src_path"])].add(signature(row))

    return {
        path
        for path, new_sets in staged_sets.items()
        if new_sets != published_sets.get(path, set())
    }


def affected_caller_paths(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    changed_paths: set[str],
    deleted_paths: set[str],
    changed_importer_paths: set[str],
) -> list[str]:
    """Unchanged files whose outgoing call edges must be rebuilt.

    A modified/deleted target invalidates incoming call edges because symbol
    row ids are recreated. Files whose resolved import bindings actually changed
    also need their calls rebuilt. When any file changes, existing unresolved
    call sites are retried because a function may have become available.
    """
    targets = tuple(sorted(changed_paths | deleted_paths))
    found: set[str] = set(changed_importer_paths)
    if targets:
        placeholders = ",".join("?" for _ in targets)
        rows = connection.execute(
            f"""
            SELECT DISTINCT src.rel_path
            FROM edges e
            JOIN files src ON src.id = e.src_file_id AND src.repo_id = e.repo_id
            JOIN files dst ON dst.id = e.dst_file_id AND dst.repo_id = e.repo_id
            WHERE e.repo_id = ?
              AND e.kind = 'calls'
              AND dst.rel_path IN ({placeholders})
            """,
            (repo_id, *targets),
        ).fetchall()
        found.update(str(row["rel_path"]) for row in rows)

        unresolved = connection.execute(
            """
            SELECT DISTINCT f.rel_path
            FROM edges e
            JOIN files f ON f.id = e.src_file_id AND f.repo_id = e.repo_id
            WHERE e.repo_id = ? AND e.kind = 'calls' AND e.status <> 'resolved'
            """,
            (repo_id,),
        ).fetchall()
        found.update(str(row["rel_path"]) for row in unresolved)

    return sorted(path for path in found if path not in changed_paths and path not in deleted_paths)


def reparse_unchanged_callers(
    staged: sqlite3.Connection,
    published: sqlite3.Connection,
    *,
    repo_id: int,
    root: Path,
    paths: list[str],
    max_bytes: int,
    cancel_check=None,
) -> list[str]:
    """Parse only call sites of unchanged caller files whose context changed."""
    if not paths:
        return []
    placeholders = ",".join("?" for _ in paths)
    rows = published.execute(
        f"SELECT rel_path, language FROM files WHERE repo_id = ? AND rel_path IN ({placeholders})",
        (repo_id, *paths),
    ).fetchall()
    languages = {str(row["rel_path"]): row["language"] for row in rows}
    collected: list[str] = []
    for rel_path in paths:
        if cancel_check is not None:
            cancel_check()
        language = languages.get(rel_path)
        if not language:
            continue
        try:
            path = resolve_within_root(root, tuple(rel_path.split("/")))
            if not path.is_file():
                continue
            with path.open("rb") as handle:
                source = handle.read(max_bytes + 1)
            if len(source) > max_bytes:
                continue
            result = parse_source(str(language), source)
            if result.error is not None:
                continue
            inserted = record_call_sites(
                staged,
                repo_id=repo_id,
                rel_path=rel_path,
                symbols=result.symbols,
                calls=result.calls,
            )
            if inserted:
                collected.append(rel_path)
        except (AppError, OSError, ValueError) as exc:
            logger.warning(
                "call_reparse_failed",
                extra={
                    "event": "call_reparse_failed",
                    "repo_id": repo_id,
                    "path": rel_path,
                    "error_type": type(exc).__name__,
                },
            )
    return collected


def resolve_staged_calls(
    staged: sqlite3.Connection,
    published: sqlite3.Connection,
    *,
    repo_id: int,
    root: Path,
    known_paths: list[str],
    staged_paths: set[str],
    cancel_check=None,
) -> CallStats:
    """Resolve every staged call site and write call edges into staging."""
    rows = staged.execute(
        """
        SELECT src_path, caller_qualname, caller_start_line, callee_text,
               callee_name, qualifier, call_type, line, col
        FROM staged_call_site WHERE repo_id = ? ORDER BY id
        """,
        (repo_id,),
    ).fetchall()
    stats = CallStats(call_sites=len(rows))
    if not rows:
        return stats

    ensure_path_reference_table(staged)
    symbols = _symbol_index(
        staged, published, repo_id=repo_id, staged_paths=staged_paths
    )
    by_path: dict[str, list[_Symbol]] = defaultdict(list)
    for symbol in symbols:
        by_path[symbol.path].append(symbol)
    for values in by_path.values():
        values.sort(key=lambda item: (item.start_line, item.qualname))

    bindings = _binding_index(
        staged, published, repo_id=repo_id, caller_paths={row["src_path"] for row in rows}
    )
    resolver = ImportResolver(root, known_paths)

    ensure_path_reference_table(staged)
    staged.execute(
        "CREATE TABLE IF NOT EXISTS staged_call_reference ("
        "edge_id INTEGER PRIMARY KEY, src_symbol_qualname TEXT NOT NULL, "
        "src_symbol_start_line INTEGER NOT NULL, dst_symbol_qualname TEXT, "
        "dst_symbol_start_line INTEGER)"
    )

    for row in rows:
        if cancel_check is not None:
            cancel_check()
        site = _CallSite(
            src_path=str(row["src_path"]),
            caller_qualname=str(row["caller_qualname"]),
            caller_start_line=int(row["caller_start_line"]),
            callee_text=str(row["callee_text"]),
            callee_name=str(row["callee_name"]),
            qualifier=row["qualifier"],
            call_type=str(row["call_type"]),
            line=int(row["line"]),
            col=int(row["col"]),
        )
        caller = _find_symbol(
            by_path,
            site.src_path,
            qualname=site.caller_qualname,
            start_line=site.caller_start_line,
        )
        resolution = _resolve(
            site,
            caller=caller,
            by_path=by_path,
            bindings=bindings.get(site.src_path, {}),
            resolver=resolver,
            language=_language_for(published, repo_id, site.src_path),
        )
        if resolution.status == "resolved":
            stats.resolved += 1
        elif resolution.status == "ambiguous":
            stats.ambiguous += 1
        else:
            stats.unresolved += 1

        target = resolution.target
        target_kind = "file" if target is not None else "unresolved"
        cursor = staged.execute(
            _STAGED_EDGE_INSERT,
            (
                repo_id,
                UNSTAGED_SOURCE_ID,
                None,
                site.callee_text,
                target_kind,
                resolution.confidence,
                resolution.strategy,
                resolution.reason,
                site.line,
                site.col,
                resolution.status,
                site.call_type,
                site.callee_name,
                site.qualifier,
            ),
        )
        edge_id = int(cursor.lastrowid)
        staged.execute(
            "INSERT INTO staged_edge_reference (edge_id, src_path, target_path) VALUES (?, ?, ?)",
            (edge_id, site.src_path, resolution.target_path),
        )
        staged.execute(
            """
            INSERT INTO staged_call_reference (
                edge_id, src_symbol_qualname, src_symbol_start_line,
                dst_symbol_qualname, dst_symbol_start_line
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                edge_id,
                site.caller_qualname,
                site.caller_start_line,
                target.qualname if target is not None else None,
                target.start_line if target is not None else None,
            ),
        )
    return stats


def _symbol_index(
    staged: sqlite3.Connection,
    published: sqlite3.Connection,
    *,
    repo_id: int,
    staged_paths: set[str],
) -> list[_Symbol]:
    result: list[_Symbol] = []
    published_rows = published.execute(
        """
        SELECT f.rel_path, s.name, s.qualname, s.kind, s.start_line,
               s.is_exported, parent.qualname AS parent_qualname
        FROM symbols s
        JOIN files f ON f.id = s.file_id
        LEFT JOIN symbols parent ON parent.id = s.parent_symbol_id
        WHERE s.repo_id = ? AND s.kind IN ('function', 'method', 'class')
        """,
        (repo_id,),
    ).fetchall()
    for row in published_rows:
        path = str(row["rel_path"])
        if path in staged_paths:
            continue
        result.append(
            _Symbol(
                path=path,
                name=str(row["name"]),
                qualname=str(row["qualname"]),
                kind=str(row["kind"]),
                start_line=int(row["start_line"]),
                is_exported=bool(row["is_exported"]),
                parent_qualname=row["parent_qualname"],
            )
        )

    staged_rows = staged.execute(
        """
        SELECT f.rel_path, s.name, s.qualname, s.kind, s.start_line,
               s.is_exported, parent.qualname AS parent_qualname
        FROM symbols s
        JOIN files f ON f.id = s.file_id
        LEFT JOIN symbols parent ON parent.id = s.parent_symbol_id
        WHERE s.repo_id = ? AND s.kind IN ('function', 'method', 'class')
        """,
        (repo_id,),
    ).fetchall()
    for row in staged_rows:
        result.append(
            _Symbol(
                path=str(row["rel_path"]),
                name=str(row["name"]),
                qualname=str(row["qualname"]),
                kind=str(row["kind"]),
                start_line=int(row["start_line"]),
                is_exported=bool(row["is_exported"]),
                parent_qualname=row["parent_qualname"],
            )
        )
    return result


def _binding_index(
    staged: sqlite3.Connection,
    published: sqlite3.Connection,
    *,
    repo_id: int,
    caller_paths: set[str],
) -> dict[str, dict[str, _Binding]]:
    staged_rows = staged.execute(
        """
        SELECT r.src_path, r.target_path, e.target_specifier, e.imported_name,
               e.alias, e.import_type, e.status, e.resolution
        FROM edges e
        JOIN staged_edge_reference r ON r.edge_id = e.id
        WHERE e.repo_id = ? AND e.kind IN ('imports', 're_exports')
        """,
        (repo_id,),
    ).fetchall()
    staged_sources = {str(row["src_path"]) for row in staged_rows}

    rows = list(staged_rows)
    main_rows = published.execute(
        """
        SELECT src.rel_path AS src_path, dst.rel_path AS target_path,
               e.target_specifier, e.imported_name, e.alias, e.import_type,
               e.status, e.resolution
        FROM edges e
        JOIN files src ON src.id = e.src_file_id
        LEFT JOIN files dst ON dst.id = e.dst_file_id
        WHERE e.repo_id = ? AND e.kind IN ('imports', 're_exports')
        """,
        (repo_id,),
    ).fetchall()
    rows.extend(row for row in main_rows if str(row["src_path"]) not in staged_sources)

    result: dict[str, dict[str, _Binding]] = defaultdict(dict)
    for row in rows:
        if str(row["src_path"]) not in caller_paths:
            continue
        binding = _binding(row)
        if binding is not None:
            result[binding.local + "\0" + str(row["src_path"])] = binding
    # Re-key by source path without leaking the composite key into the API.
    keyed: dict[str, dict[str, _Binding]] = defaultdict(dict)
    for composite, binding in result.items():
        src_path = composite.split("\0", 1)[1]
        keyed[src_path][binding.local] = binding
    return keyed


def _binding(row: sqlite3.Row) -> _Binding | None:
    import_type = str(row["import_type"] or "")
    target_path = row["target_path"]
    status = str(row["status"])
    module = str(row["target_specifier"])
    imported_name = row["imported_name"]
    alias = row["alias"]
    resolution = str(row["resolution"])

    local: str | None
    if import_type in {"named", "relative", "re_export"}:
        local = str(alias or imported_name or "")
    elif import_type == "default":
        local = str(alias or imported_name or "")
    elif import_type == "namespace":
        local = str(alias or "")
    elif import_type == "module":
        # ``import a.b`` binds ``a`` to a package, not to a/b.py. Only resolve
        # module-qualified calls when an explicit alias names the file.
        local = str(alias or "")
        if not alias:
            return None
    else:
        return None
    if not local:
        return None
    return _Binding(
        local=local,
        module=module,
        target_path=str(target_path) if target_path else None,
        imported_name=str(imported_name) if imported_name else None,
        import_type=import_type,
        resolution=resolution,
        status=status,
    )


def _resolve(
    site: _CallSite,
    *,
    caller: _Symbol | None,
    by_path: dict[str, list[_Symbol]],
    bindings: dict[str, _Binding],
    resolver: ImportResolver,
    language: str | None,
) -> _Resolution:
    if site.call_type == "dynamic":
        return _Resolution(
            status="unresolved",
            target_path=None,
            target=None,
            confidence="estimated",
            strategy="dynamic",
            reason="Dynamic call target cannot be resolved statically.",
        )
    if site.call_type == "shadowed":
        return _Resolution(
            status="unresolved",
            target_path=None,
            target=None,
            confidence="estimated",
            strategy="dynamic",
            reason="A parameter shadows this name, so the call target is dynamic.",
        )

    enclosing = caller.parent_qualname if caller is not None else None
    qualifier = site.qualifier
    callee = site.callee_name

    if qualifier in {"self", "cls", "this"}:
        if enclosing:
            candidate = _find_symbol(
                by_path, site.src_path, qualname=f"{enclosing}.{callee}"
            )
            if candidate is not None:
                return _resolved(candidate, "same_file", "verified", "same_class_method")
        return _unresolved("Method target is not defined on the enclosing class.")

    if qualifier is None:
        local = _find_same_file(
            by_path.get(site.src_path, []), callee, parent_qualname=None
        )
        if local is not None:
            return _resolved(local, "same_file", "verified", "same_file")
        if any(item.name == callee for item in by_path.get(site.src_path, [])):
            return _ambiguous("Multiple same-file symbols share this name.")
        binding = bindings.get(callee)
        if binding is not None:
            return _resolve_binding(binding, callee, None, by_path, resolver, language)
        return _unresolved("No same-file function or explicit import matches this name.")

    # Qualified call: an import binding, a same-file class, or a dynamic object.
    binding = bindings.get(qualifier)
    if binding is not None:
        return _resolve_binding(binding, callee, qualifier, by_path, resolver, language)

    same_file_class = _find_symbol(by_path, site.src_path, qualname=qualifier, kind="class")
    if same_file_class is not None:
        candidate = _find_symbol(
            by_path, site.src_path, qualname=f"{same_file_class.qualname}.{callee}"
        )
        if candidate is not None:
            return _resolved(candidate, "same_file", "estimated", "same_file_class")
        return _unresolved("The qualified class has no method with this name.")

    return _unresolved(
        "Qualified call uses an object whose type cannot be established statically."
    )


def _resolve_binding(
    binding: _Binding,
    callee: str,
    qualifier: str | None,
    by_path: dict[str, list[_Symbol]],
    resolver: ImportResolver,
    language: str | None,
) -> _Resolution:
    if not binding.usable:
        return _Resolution(
            status="unresolved" if binding.status != "ambiguous" else "ambiguous",
            target_path=None,
            target=None,
            confidence="estimated",
            strategy=binding.resolution,
            reason=f"Import '{binding.module}' is {binding.status}.",
        )
    target_path = binding.target_path
    assert target_path is not None
    candidates = by_path.get(target_path, [])

    if binding.imported_name == "default":
        default = _default_target(candidates, callee)
        if default is not None:
            return _resolved(default, binding.resolution, "estimated", "default_import")
        return _unresolved("Default import has no unique exported function.")

    if qualifier is None:
        imported = binding.imported_name
        if imported and imported != "*":
            direct = _find_symbol_values(candidates, imported)
            if direct is not None:
                return _resolved(direct, binding.resolution, "verified", "import_binding")
        # ``from package import module`` followed by ``module.func()``: the
        # imported name can be a module rather than a symbol.
        direct = _find_same_file(candidates, callee, parent_qualname=None)
        if direct is not None:
            return _resolved(
                direct, binding.resolution, "estimated", "imported_module_symbol"
            )
        return _unresolved("The imported name does not resolve to a known function.")

    # Qualified: namespace/module import or an imported class.
    imported = binding.imported_name
    if imported and imported not in {"*", "default"}:
        owner = _find_symbol_values(candidates, imported)
        if owner is not None and owner.kind == "class":
            method = _find_symbol_values(candidates, f"{owner.qualname}.{callee}")
            if method is not None:
                return _resolved(
                    method, binding.resolution, "verified", "imported_class_method"
                )
            return _unresolved("The imported class has no method with this name.")
        if owner is not None and owner.kind in {"function", "method"}:
            return _unresolved("A function object's attributes cannot be resolved statically.")

    namespace_symbol = _find_same_file(candidates, callee, parent_qualname=None)
    if namespace_symbol is not None:
        return _resolved(
            namespace_symbol, binding.resolution, "estimated", "namespace_import"
        )
    return _unresolved("The namespace import has no matching top-level function.")


def _default_target(candidates: list[_Symbol], callee: str) -> _Symbol | None:
    named = [
        item
        for item in candidates
        if item.name == callee and item.parent_qualname is None and item.is_exported
    ]
    if len(named) == 1:
        return named[0]
    exported = [
        item
        for item in candidates
        if item.parent_qualname is None
        and item.is_exported
        and item.kind in {"function", "class"}
    ]
    return exported[0] if len(exported) == 1 else None


def _resolved(
    target: _Symbol, strategy: str, confidence: str, reason: str
) -> _Resolution:
    return _Resolution(
        status="resolved",
        target_path=target.path,
        target=target,
        confidence=confidence,
        strategy=strategy,
        reason=reason,
    )


def _ambiguous(reason: str) -> _Resolution:
    return _Resolution(
        status="ambiguous",
        target_path=None,
        target=None,
        confidence="estimated",
        strategy="name_match",
        reason=reason,
    )


def _unresolved(reason: str) -> _Resolution:
    return _Resolution(
        status="unresolved",
        target_path=None,
        target=None,
        confidence="estimated",
        strategy="unknown",
        reason=reason,
    )


def _find_same_file(
    candidates: list[_Symbol], name: str, *, parent_qualname: str | None
) -> _Symbol | None:
    matches = [
        item
        for item in candidates
        if item.name == name
        and item.parent_qualname == parent_qualname
        and item.kind in {"function", "class"}
    ]
    return matches[0] if len(matches) == 1 else None


def _find_symbol(
    by_path: dict[str, list[_Symbol]],
    path: str,
    *,
    qualname: str | None = None,
    start_line: int | None = None,
    kind: str | None = None,
) -> _Symbol | None:
    for item in by_path.get(path, []):
        if qualname is not None and item.qualname != qualname:
            continue
        if start_line is not None and item.start_line != start_line:
            continue
        if kind is not None and item.kind != kind:
            continue
        return item
    return None


def _find_symbol_values(candidates: list[_Symbol], name: str) -> _Symbol | None:
    exact = [item for item in candidates if item.qualname == name]
    if len(exact) == 1:
        return exact[0]
    top_level = [
        item for item in candidates if item.name == name and item.parent_qualname is None
    ]
    return top_level[0] if len(top_level) == 1 else None


def _language_for(
    connection: sqlite3.Connection, repo_id: int, rel_path: str
) -> str | None:
    row = connection.execute(
        "SELECT language FROM files WHERE repo_id = ? AND rel_path = ?",
        (repo_id, rel_path),
    ).fetchone()
    return str(row["language"]) if row is not None and row["language"] else None
