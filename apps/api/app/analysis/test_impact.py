"""Static test discovery, test-to-function mapping and change-risk analysis.

The catalog is derived from the published symbols and call graph plus a
conservative AST scan of JavaScript/TypeScript test declarations. It is not a
second dependency engine: production reachability uses the Phase 9.6 call edges.
Nothing here executes tests, reads non-test source for evidence, or treats a
test name/path as proof of runtime coverage.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.analysis.change_impact import ChangeImpactLimits, analyze_change_impact
from app.core.config import Settings
from app.core.errors import AppError
from app.core.paths import resolve_within_root
from app.git.models import GitContext
from app.git.runner import GitRunner
from app.indexer.filters import language_for, looks_binary
from app.parsers.base import MAX_CALL_TEXT_CHARS, SourceContext, string_value
from app.parsers.engine import parse_source
from app.parsers.tree_sitter_cache import parser_for
from app.services.repos import get_repository_row

MAX_TEST_FILES = 500
MAX_TESTS = 2_000
MAX_TEST_BYTES = 1_048_576
MAX_RELATIONS_PER_TEST = 500
MAX_CALL_CHAIN = 12
DEFAULT_MAPPING_DEPTH = 6

_TEST_DIRS = frozenset({"test", "tests", "__tests__", "spec", "specs", "e2e", "testing"})
_PY_TEST_FILE = re.compile(r"^(test_.*|.*_test)\.pyi?$", re.IGNORECASE)
_JS_TEST_FILE = re.compile(r".*\.(test|spec)\.(js|jsx|ts|tsx|mjs|cjs)$", re.IGNORECASE)
_SUITE_CALLS = frozenset({"describe", "context", "suite"})
_TEST_CALLS = frozenset({"it", "test", "specify"})
_TEST_MODIFIERS = frozenset({"only", "skip", "todo", "concurrent", "failing", "each"})
_PY_BUILTINS = frozenset(
    {
        "object",
        "len",
        "range",
        "str",
        "int",
        "float",
        "list",
        "dict",
        "set",
        "tuple",
        "bool",
        "print",
        "isinstance",
        "issubclass",
        "super",
        "type",
        "Exception",
        "ValueError",
        "TypeError",
        "KeyError",
        "RuntimeError",
        "min",
        "max",
        "sum",
        "sorted",
        "enumerate",
        "zip",
        "open",
    }
)
_FRAMEWORK_CALLS = frozenset(
    {
        "expect",
        "assert",
        "beforeEach",
        "afterEach",
        "beforeAll",
        "afterAll",
        "jest",
        "vi",
        "render",
        "screen",
        "fireEvent",
        "waitFor",
        "userEvent",
        "act",
        "describe",
        "context",
        "suite",
        "it",
        "test",
        "specify",
        "toBe",
        "toEqual",
        "toStrictEqual",
        "toContain",
        "toHaveLength",
        "toHaveBeenCalled",
        "toHaveBeenCalledWith",
        "toThrow",
        "toBeTruthy",
        "toBeFalsy",
        "toBeNull",
        "toBeUndefined",
        "resolves",
        "rejects",
    }
)

_cache: "OrderedDict[tuple[str, int, int], TestCatalog]" = OrderedDict()
_cache_lock = threading.Lock()


@dataclass(frozen=True, slots=True)
class FunctionRef:
    id: int
    file_id: int
    path: str
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    is_exported: bool
    visibility: str | None
    is_test_file: bool


@dataclass(slots=True)
class Relation:
    function_id: int
    depth: int
    direct: bool
    chain: list[str]
    call_sites: list[dict[str, Any]]


@dataclass(slots=True)
class TestDescriptor:
    id: str
    file_id: int
    path: str
    name: str
    qualname: str
    framework: str
    confidence: str
    reason: str
    start_line: int
    end_line: int
    parent: str | None
    direct_function_ids: tuple[int, ...] = ()
    relations: dict[int, Relation] = field(default_factory=dict)
    unresolved_calls: int = 0
    discovery: str = "test"


@dataclass(slots=True)
class TestCatalog:
    repo_id: int
    generation: int
    tests: list[TestDescriptor]
    by_id: dict[str, TestDescriptor]
    function_tests: dict[int, list[tuple[str, Relation]]]
    functions: dict[int, FunctionRef]
    test_files: set[str]
    truncated: bool
    unresolved_relations: int = 0


@dataclass(frozen=True, slots=True)
class _DirectCall:
    callee_name: str
    callee_text: str
    qualifier: str | None
    call_type: str
    line: int
    col: int


def is_test_path(path: str) -> bool:
    parts = path.casefold().split("/")
    name = parts[-1]
    if _PY_TEST_FILE.match(name) or _JS_TEST_FILE.match(name):
        return True
    return bool(set(parts[:-1]) & _TEST_DIRS)


def strong_test_filename(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return bool(_PY_TEST_FILE.match(name) or _JS_TEST_FILE.match(name))


def get_test_catalog(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    depth: int = DEFAULT_MAPPING_DEPTH,
) -> TestCatalog:
    root_row = get_repository_row(connection, repo_id)
    database = str(connection.execute("PRAGMA database_list").fetchone()["file"] or ":memory:")
    generation = int(root_row["index_generation"])
    key = (database, repo_id, generation)
    with _cache_lock:
        cached = _cache.get(key)
        if cached is not None:
            _cache.move_to_end(key)
            return cached
    catalog = _build_catalog(
        connection,
        repo_id,
        generation,
        Path(str(root_row["root_path"])),
        settings,
        depth=min(max(depth, 1), DEFAULT_MAPPING_DEPTH),
    )
    latest = connection.execute(
        "SELECT index_generation FROM repos WHERE id = ?", (repo_id,)
    ).fetchone()
    if latest is not None and int(latest["index_generation"]) != generation:
        generation = int(latest["index_generation"])
        catalog = _build_catalog(
            connection,
            repo_id,
            generation,
            Path(str(root_row["root_path"])),
            settings,
            depth=min(max(depth, 1), DEFAULT_MAPPING_DEPTH),
        )
    with _cache_lock:
        _cache[key] = catalog
        _cache.move_to_end(key)
        while len(_cache) > 1:
            _cache.popitem(last=False)
    return catalog


def invalidate_test_catalog(repo_id: int) -> None:
    with _cache_lock:
        for key in [key for key in _cache if key[1] == repo_id]:
            del _cache[key]


def _build_catalog(
    connection: sqlite3.Connection,
    repo_id: int,
    generation: int,
    root: Path,
    settings: Settings,
    *,
    depth: int,
) -> TestCatalog:
    function_rows = connection.execute(
        """
        SELECT s.id, s.file_id, s.name, s.qualname, s.kind, s.start_line,
               s.end_line, s.is_exported, s.visibility, f.rel_path
        FROM symbols s
        JOIN files f ON f.id = s.file_id
        WHERE s.repo_id = ? AND s.kind IN ('function', 'method', 'class')
        """,
        (repo_id,),
    ).fetchall()
    functions: dict[int, FunctionRef] = {}
    by_path: dict[str, list[FunctionRef]] = defaultdict(list)
    by_qualname: dict[tuple[str, str], list[FunctionRef]] = defaultdict(list)
    for row in function_rows:
        ref = FunctionRef(
            id=int(row["id"]),
            file_id=int(row["file_id"]),
            path=str(row["rel_path"]),
            name=str(row["name"]),
            qualname=str(row["qualname"]),
            kind=str(row["kind"]),
            start_line=int(row["start_line"]),
            end_line=int(row["end_line"]),
            is_exported=bool(row["is_exported"]),
            visibility=row["visibility"],
            is_test_file=is_test_path(str(row["rel_path"])),
        )
        functions[ref.id] = ref
        by_path[ref.path].append(ref)
        by_qualname[(ref.path, ref.qualname)].append(ref)

    adjacency = _call_adjacency(connection, repo_id)
    file_rows = connection.execute(
        "SELECT id, rel_path, language FROM files WHERE repo_id = ? "
        "AND language IS NOT NULL AND parse_status IN ('ok', 'partial') "
        "ORDER BY rel_path",
        (repo_id,),
    ).fetchall()
    test_files = [
        row
        for row in file_rows
        if is_test_path(str(row["rel_path"]))
    ][:MAX_TEST_FILES]
    test_file_paths = {str(row["rel_path"]) for row in test_files}
    truncated = len([row for row in file_rows if is_test_path(str(row["rel_path"]))]) > MAX_TEST_FILES

    descriptors: list[TestDescriptor] = []
    unresolved_relations = 0
    import_bindings = _import_bindings(connection, repo_id, test_file_paths)
    symbol_index = (by_path, by_qualname)

    for row in test_files:
        file_id = int(row["id"])
        rel_path = str(row["rel_path"])
        language = str(row["language"])
        symbols = [ref for ref in by_path.get(rel_path, []) if ref.kind in {"function", "method"}]
        if language == "python":
            for symbol in symbols:
                if not symbol.name.startswith("test_"):
                    continue
                framework = "unittest" if "." in symbol.qualname else "pytest"
                confidence = "verified" if strong_test_filename(rel_path) else "estimated"
                reason = (
                    f"{framework} naming convention: test_* function"
                    + ("" if strong_test_filename(rel_path) else " in a test directory")
                    + "; decorators/parameterisation are not interpreted"
                )
                descriptors.append(
                    TestDescriptor(
                        id=f"t{file_id}:{symbol.start_line}:p",
                        file_id=file_id,
                        path=rel_path,
                        name=symbol.name,
                        qualname=symbol.qualname,
                        framework=framework,
                        confidence=confidence,
                        reason=reason,
                        start_line=symbol.start_line,
                        end_line=symbol.end_line,
                        parent=symbol.qualname.rsplit(".", 1)[0] if "." in symbol.qualname else None,
                    )
                )
            continue
        if language not in {"javascript", "typescript", "tsx"}:
            continue
        try:
            source = _read_test_source(root, rel_path)
            if source is None:
                continue
            discovered = _scan_js_tests(source, language)
        except Exception:
            continue
        for index, item in enumerate(discovered):
            direct_ids: list[int] = []
            unresolved = 0
            for call in item.calls:
                target = _resolve_test_call(
                    call,
                    rel_path,
                    symbol_index,
                    import_bindings.get(rel_path, {}),
                )
                if target is not None:
                    direct_ids.append(target.id)
                elif call.callee_name.casefold() not in _FRAMEWORK_CALLS:
                    unresolved += 1
            descriptors.append(
                TestDescriptor(
                    id=f"t{file_id}:{item.start_line}:j{index}",
                    file_id=file_id,
                    path=rel_path,
                    name=item.name,
                    qualname=" > ".join([*item.parents, item.name]),
                    framework=item.framework,
                    confidence="verified" if strong_test_filename(rel_path) else "estimated",
                    reason=f"explicit {item.framework} {item.kind} call with a string title",
                    start_line=item.start_line,
                    end_line=item.end_line,
                    parent=item.parents[-1] if item.parents else None,
                    direct_function_ids=tuple(dict.fromkeys(direct_ids)),
                    unresolved_calls=unresolved,
                    discovery=item.kind,
                )
            )

    # Python direct calls come from published call edges. JS direct calls were
    # resolved from the test callback AST.
    for descriptor in descriptors:
        if descriptor.framework in {"pytest", "unittest"}:
            direct = _direct_test_edges(connection, repo_id, descriptor)
            descriptor.direct_function_ids = tuple(dict.fromkeys(item[0] for item in direct))
            descriptor.unresolved_calls = _unresolved_test_calls(
                connection, repo_id, descriptor
            )

    descriptors_truncated = len(descriptors) > MAX_TESTS
    descriptors = descriptors[:MAX_TESTS]
    by_id = {item.id: item for item in descriptors}
    function_tests: dict[int, list[tuple[str, Relation]]] = defaultdict(list)
    for descriptor in descriptors:
        _map_test(
            connection,
            repo_id,
            descriptor,
            functions,
            adjacency,
            function_tests,
            depth=depth,
        )
        unresolved_relations += descriptor.unresolved_calls
    for values in function_tests.values():
        values.sort(key=lambda pair: (0 if pair[1].direct else 1, pair[1].depth, pair[0]))

    return TestCatalog(
        repo_id=repo_id,
        generation=generation,
        tests=descriptors,
        by_id=by_id,
        function_tests=dict(function_tests),
        functions=functions,
        test_files=test_file_paths,
        truncated=truncated or descriptors_truncated,
        unresolved_relations=unresolved_relations,
    )


def _call_adjacency(
    connection: sqlite3.Connection, repo_id: int
) -> dict[int, list[tuple[int, int, int, str, str]]]:
    rows = connection.execute(
        """
        SELECT src_symbol_id AS src, dst_symbol_id AS dst, line, col,
               confidence, resolution
        FROM edges
        WHERE repo_id = ? AND kind = 'calls' AND status = 'resolved'
          AND src_symbol_id IS NOT NULL AND dst_symbol_id IS NOT NULL
        ORDER BY line, col, id
        """,
        (repo_id,),
    ).fetchall()
    adjacency: dict[int, list[tuple[int, int, int, str, str]]] = defaultdict(list)
    for row in rows:
        adjacency[int(row["src"])].append(
            (
                int(row["dst"]),
                int(row["line"]),
                int(row["col"]),
                str(row["confidence"]),
                str(row["resolution"]),
            )
        )
    return dict(adjacency)


def _direct_test_edges(
    connection: sqlite3.Connection, repo_id: int, descriptor: TestDescriptor
) -> list[tuple[int, int, int]]:
    rows = connection.execute(
        """
        SELECT dst_symbol_id, line, col
        FROM edges
        WHERE repo_id = ? AND kind = 'calls' AND status = 'resolved'
          AND src_symbol_id = ? AND dst_symbol_id IS NOT NULL
        ORDER BY line, col, id
        """,
        (repo_id, _symbol_id_for_test(connection, descriptor)),
    ).fetchall()
    return [(int(row["dst_symbol_id"]), int(row["line"]), int(row["col"])) for row in rows]


def _symbol_id_for_test(
    connection: sqlite3.Connection, descriptor: TestDescriptor
) -> int:
    row = connection.execute(
        "SELECT id FROM symbols WHERE file_id = ? AND qualname = ? AND start_line = ? LIMIT 1",
        (descriptor.file_id, descriptor.qualname, descriptor.start_line),
    ).fetchone()
    return int(row["id"]) if row is not None else 0


def _unresolved_test_calls(
    connection: sqlite3.Connection, repo_id: int, descriptor: TestDescriptor
) -> int:
    rows = connection.execute(
        """
        SELECT target_specifier, imported_name
        FROM edges
        WHERE repo_id = ? AND kind = 'calls' AND status <> 'resolved'
          AND src_symbol_id = ?
        """,
        (repo_id, _symbol_id_for_test(connection, descriptor)),
    ).fetchall()
    return sum(
        1
        for row in rows
        if str(row["imported_name"] or row["target_specifier"]) not in _PY_BUILTINS
    )


def _map_test(
    connection: sqlite3.Connection,
    repo_id: int,
    descriptor: TestDescriptor,
    functions: dict[int, FunctionRef],
    adjacency: dict[int, list[tuple[int, int, int, str, str]]],
    function_tests: dict[int, list[tuple[str, Relation]]],
    *,
    depth: int,
) -> None:
    test_symbol_id = 0
    if descriptor.framework in {"pytest", "unittest"}:
        test_symbol_id = _symbol_id_for_test(connection, descriptor)
    parent: dict[int, int | None] = {}
    queue: deque[int] = deque()
    seen: dict[int, Relation] = {}

    if test_symbol_id:
        direct_edges = _direct_test_edges(connection, repo_id, descriptor)
        for target, line, col in direct_edges:
            if target in seen or target not in functions:
                continue
            relation = Relation(
                function_id=target,
                depth=1,
                direct=True,
                chain=_reconstruct_chain(functions, test_symbol_id, target, parent),
                call_sites=[
                    {
                        "line": line,
                        "col": col,
                        "callee": functions[target].name,
                        "kind": "resolved_call",
                    }
                ],
            )
            seen[target] = relation
            parent[target] = None
            queue.append(target)
    else:
        for function_id in dict.fromkeys(descriptor.direct_function_ids):
            if function_id in seen or function_id not in functions:
                continue
            relation = Relation(
                function_id=function_id,
                depth=1,
                direct=True,
                chain=_reconstruct_chain(functions, test_symbol_id, function_id, parent),
                call_sites=[
                    {
                        "line": descriptor.start_line,
                        "col": 1,
                        "callee": functions[function_id].name,
                        "kind": "test_call",
                    }
                ],
            )
            seen[function_id] = relation
            parent[function_id] = None
            queue.append(function_id)

    while queue:
        current = queue.popleft()
        current_relation = seen[current]
        if current_relation.depth >= depth:
            continue
        for target, edge_line, edge_col, confidence, resolution in adjacency.get(current, []):
            if target in seen or target not in functions:
                continue
            parent[target] = current
            relation = Relation(
                function_id=target,
                depth=current_relation.depth + 1,
                direct=False,
                chain=_reconstruct_chain(functions, test_symbol_id, target, parent),
                call_sites=[
                    *current_relation.call_sites,
                    {
                        "line": edge_line,
                        "col": edge_col,
                        "callee": functions[target].name,
                        "kind": "resolved_call",
                        "confidence": confidence,
                        "resolution": resolution,
                    },
                ],
            )
            seen[target] = relation
            if len(seen) >= MAX_RELATIONS_PER_TEST:
                break
            queue.append(target)
    descriptor.relations = seen
    for function_id, relation in seen.items():
        if functions[function_id].is_test_file:
            continue
        function_tests[function_id].append((descriptor.id, relation))


def _reconstruct_chain(
    functions: dict[int, FunctionRef],
    test_symbol_id: int,
    function_id: int,
    parent: dict[int, int | None],
) -> list[str]:
    chain: list[str] = []
    if test_symbol_id and test_symbol_id in functions:
        test_ref = functions[test_symbol_id]
        chain.append(f"{test_ref.path}:{test_ref.qualname}")
    path: list[int] = []
    cursor: int | None = function_id
    while cursor is not None:
        path.append(cursor)
        cursor = parent.get(cursor)
    for item in reversed(path):
        ref = functions.get(item)
        if ref is not None:
            chain.append(f"{ref.path}:{ref.qualname}")
    return chain


def _read_test_source(root: Path, rel_path: str) -> bytes | None:
    try:
        path = resolve_within_root(root, tuple(rel_path.split("/")))
        if not path.is_file():
            return None
        with path.open("rb") as handle:
            source = handle.read(MAX_TEST_BYTES + 1)
        if len(source) > MAX_TEST_BYTES or looks_binary(source[:8192]):
            return None
        return source
    except (AppError, OSError):
        return None


@dataclass(slots=True)
class _DiscoveredTest:
    name: str
    kind: str
    framework: str
    start_line: int
    end_line: int
    parents: list[str]
    calls: list[_DirectCall]


def _scan_js_tests(source: bytes, language: str) -> list[_DiscoveredTest]:
    grammar = {"javascript": "javascript", "typescript": "typescript", "tsx": "tsx"}[language]
    tree = parser_for(grammar).parse(source)
    context = SourceContext(source)
    result = parse_source(language, source)
    framework = "javascript"
    for item in result.imports:
        module = item.module.casefold()
        if "vitest" in module:
            framework = "vitest"
        elif "jest" in module:
            framework = "jest"
        elif "mocha" in module:
            framework = "mocha"
        elif "@testing-library" in module and framework == "javascript":
            framework = "testing-library"

    tests: list[_DiscoveredTest] = []
    suite_names: list[str] = []

    def callee_parts(node):
        if node is None:
            return None, None
        if node.type == "identifier":
            return context.text(node), None
        if node.type == "member_expression":
            prop = node.child_by_field_name("property")
            obj = node.child_by_field_name("object")
            if prop is None or obj is None:
                return None, None
            return context.text(prop), context.text(obj)
        return None, None

    def call_arguments(call):
        arguments = call.child_by_field_name("arguments")
        return arguments.named_children if arguments is not None else []

    def call_title(call):
        for child in call_arguments(call):
            if child.type == "string":
                return string_value(child, context)
            if child.type == "template_string":
                raw = context.text(child)
                return raw.strip("`")
        return None

    def callback_node(call):
        for child in reversed(call_arguments(call)):
            if child.type in {"arrow_function", "function_expression", "function"}:
                return child
        return None

    def collect_calls(node, output):
        if node.type == "call_expression":
            prop, obj = callee_parts(node.child_by_field_name("function"))
            base = obj.split(".")[-1] if obj else prop
            if base in _SUITE_CALLS or base in _TEST_CALLS:
                return
            if prop:
                output.append(
                    _DirectCall(
                        callee_name=prop,
                        callee_text=(f"{obj}.{prop}" if obj else prop)[:MAX_CALL_TEXT_CHARS],
                        qualifier=obj,
                        call_type="method" if obj else "call",
                        line=context.position(node.start_byte)[0],
                        col=context.position(node.start_byte)[1],
                    )
                )
        for child in node.named_children:
            collect_calls(child, output)

    def walk(node):
        if node.type == "call_expression":
            prop, obj = callee_parts(node.child_by_field_name("function"))
            base = obj.split(".")[-1] if obj else prop
            if base in _SUITE_CALLS:
                title = call_title(node)
                callback = callback_node(node)
                if callback is not None:
                    suite_names.append(title or "suite")
                    walk(callback)
                    suite_names.pop()
                return
            if base in _TEST_CALLS:
                title = call_title(node)
                callback = callback_node(node)
                calls: list[_DirectCall] = []
                if callback is not None:
                    collect_calls(callback, calls)
                start_line, _ = context.position(node.start_byte)
                end_line = (
                    context.position(callback.end_byte)[0]
                    if callback is not None
                    else context.position(node.end_byte)[0]
                )
                tests.append(
                    _DiscoveredTest(
                        name=title or f"test at line {start_line}",
                        kind="suite" if base in _SUITE_CALLS else "test",
                        framework=framework,
                        start_line=start_line,
                        end_line=end_line,
                        parents=list(suite_names),
                        calls=calls,
                    )
                )
                return
        for child in node.named_children:
            walk(child)

    walk(tree.root_node)
    return tests


def _import_bindings(
    connection: sqlite3.Connection, repo_id: int, caller_paths: set[str]
) -> dict[str, dict[str, tuple[str | None, str | None, str, str, str]]]:
    if not caller_paths:
        return {}
    placeholders = ",".join("?" for _ in caller_paths)
    rows = connection.execute(
        f"""
        SELECT src.rel_path AS src_path, dst.rel_path AS target_path,
               e.target_specifier, e.imported_name, e.alias, e.import_type,
               e.status, e.resolution
        FROM edges e
        JOIN files src ON src.id = e.src_file_id
        LEFT JOIN files dst ON dst.id = e.dst_file_id
        WHERE e.repo_id = ? AND e.kind IN ('imports', 're_exports')
          AND src.rel_path IN ({placeholders})
        """,
        (repo_id, *caller_paths),
    ).fetchall()
    result: dict[str, dict[str, tuple[str | None, str | None, str, str, str]]] = defaultdict(dict)
    for row in rows:
        import_type = str(row["import_type"] or "")
        alias = row["alias"]
        imported = row["imported_name"]
        if import_type in {"named", "relative", "re_export", "default"}:
            local = str(alias or imported or "")
        elif import_type == "namespace":
            local = str(alias or "")
        elif import_type == "module":
            local = str(alias or "")
            if not alias:
                continue
        else:
            continue
        if local:
            result[str(row["src_path"])][local] = (
                row["target_path"],
                str(imported) if imported else None,
                import_type,
                str(row["status"]),
                str(row["resolution"]),
            )
    return dict(result)


def _resolve_test_call(
    call: _DirectCall,
    source_path: str,
    symbol_index: tuple[dict[str, list[FunctionRef]], dict[tuple[str, str], list[FunctionRef]]],
    bindings: dict[str, tuple[str | None, str | None, str, str, str]],
) -> FunctionRef | None:
    by_path, by_qualname = symbol_index
    name = call.callee_name

    def same_file(candidate_name: str, qualname: str | None = None) -> FunctionRef | None:
        matches = [
            item
            for item in by_path.get(source_path, [])
            if item.kind in {"function", "class"}
            and (item.qualname == qualname if qualname else item.name == candidate_name)
        ]
        return matches[0] if len(matches) == 1 else None

    def in_target(target_path: str, candidate_name: str) -> FunctionRef | None:
        exact = by_qualname.get((target_path, candidate_name), [])
        if len(exact) == 1:
            return exact[0]
        top = [
            item
            for item in by_path.get(target_path, [])
            if item.name == candidate_name and item.kind in {"function", "class"}
            and "." not in item.qualname
        ]
        return top[0] if len(top) == 1 else None

    if call.qualifier is None:
        local = same_file(name)
        if local is not None:
            return local
        binding = bindings.get(name)
        if binding is None:
            return None
        target_path, imported, import_type, status, _resolution = binding
        if status != "resolved" or target_path is None:
            return None
        if imported == "default":
            candidates = [
                item
                for item in by_path.get(target_path, [])
                if item.is_exported and item.kind in {"function", "class"}
                and "." not in item.qualname
            ]
            return candidates[0] if len(candidates) == 1 else None
        if imported and imported != "*":
            direct = in_target(target_path, imported)
            if direct is not None:
                return direct
        return in_target(target_path, name)

    binding = bindings.get(call.qualifier)
    if binding is None:
        return None
    target_path, imported, import_type, status, _resolution = binding
    if status != "resolved" or target_path is None:
        return None
    if imported and imported not in {"*", "default"}:
        owner = in_target(target_path, imported)
        if owner is not None and owner.kind == "class":
            method = by_qualname.get((target_path, f"{owner.qualname}.{name}"), [])
            return method[0] if len(method) == 1 else None
    return in_target(target_path, name)


def catalog_payload(
    catalog: TestCatalog,
    *,
    query: str | None = None,
    framework: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    needle = query.strip().casefold() if query and query.strip() else None
    items = catalog.tests
    if framework:
        wanted = framework.casefold()
        items = [item for item in items if item.framework.casefold() == wanted]
    if needle:
        items = [
            item
            for item in items
            if needle in item.name.casefold()
            or needle in item.qualname.casefold()
            or needle in item.path.casefold()
        ]
    items = sorted(items, key=lambda item: (item.path.casefold(), item.start_line, item.name))
    page = items[offset : offset + min(max(limit, 1), 500)]
    return {
        "repo_id": catalog.repo_id,
        "generation": catalog.generation,
        "total": len(items),
        "limit": min(max(limit, 1), 500),
        "offset": max(offset, 0),
        "truncated": catalog.truncated,
        "tests": [test_payload(item) for item in page],
    }


def test_payload(item: TestDescriptor) -> dict[str, Any]:
    direct = sum(1 for relation in item.relations.values() if relation.direct)
    return {
        "id": item.id,
        "file_id": item.file_id,
        "path": item.path,
        "name": item.name,
        "qualname": item.qualname,
        "framework": item.framework,
        "confidence": item.confidence,
        "reason": item.reason,
        "start_line": item.start_line,
        "end_line": item.end_line,
        "parent": item.parent,
        "discovery": item.discovery,
        "direct_function_count": direct,
        "function_count": len(item.relations),
        "unresolved_calls": item.unresolved_calls,
    }


def test_detail(catalog: TestCatalog, test_id: str) -> dict[str, Any]:
    item = catalog.by_id.get(test_id)
    if item is None:
        raise AppError("Test not found.", code="test_not_found", status_code=404)
    functions = []
    for relation in sorted(
        item.relations.values(), key=lambda value: (value.depth, value.function_id)
    ):
        ref = catalog.functions.get(relation.function_id)
        if ref is None:
            continue
        functions.append(_function_relation_payload(ref, relation))
    return {
        "repo_id": catalog.repo_id,
        "generation": catalog.generation,
        "test": test_payload(item),
        "functions": functions,
    }


def function_tests_payload(
    catalog: TestCatalog, function_id: int, *, limit: int = 100, offset: int = 0
) -> dict[str, Any]:
    function = catalog.functions.get(function_id)
    if function is None:
        raise AppError("Function not found.", code="function_not_found", status_code=404)
    pairs = catalog.function_tests.get(function_id, [])
    page = pairs[offset : offset + min(max(limit, 1), 500)]
    return {
        "repo_id": catalog.repo_id,
        "generation": catalog.generation,
        "function": _function_payload(function),
        "total": len(pairs),
        "limit": min(max(limit, 1), 500),
        "offset": max(offset, 0),
        "tests": [
            {
                **test_payload(catalog.by_id[test_id]),
                "depth": relation.depth,
                "direct": relation.direct,
                "chain": relation.chain,
                "call_sites": relation.call_sites,
            }
            for test_id, relation in page
            if test_id in catalog.by_id
        ],
    }


def function_impact_payload(
    catalog: TestCatalog, function_id: int
) -> dict[str, Any]:
    function = catalog.functions.get(function_id)
    if function is None:
        raise AppError("Function not found.", code="function_not_found", status_code=404)
    pairs = catalog.function_tests.get(function_id, [])
    direct = [pair for pair in pairs if pair[1].direct]
    transitive = [pair for pair in pairs if not pair[1].direct]
    return {
        "function": _function_payload(function),
        "direct_tests": [_test_relation_payload(catalog, pair) for pair in direct],
        "transitive_tests": [_test_relation_payload(catalog, pair) for pair in transitive],
        "covered": bool(pairs),
        "direct_count": len(direct),
        "transitive_count": len(transitive),
    }


def _test_relation_payload(
    catalog: TestCatalog, pair: tuple[str, Relation]
) -> dict[str, Any]:
    test_id, relation = pair
    item = catalog.by_id[test_id]
    return {
        **test_payload(item),
        "depth": relation.depth,
        "direct": relation.direct,
        "chain": relation.chain,
        "call_sites": relation.call_sites,
    }


def _function_payload(ref: FunctionRef) -> dict[str, Any]:
    return {
        "id": ref.id,
        "file_id": ref.file_id,
        "file_path": ref.path,
        "name": ref.name,
        "qualname": ref.qualname,
        "kind": ref.kind,
        "start_line": ref.start_line,
        "end_line": ref.end_line,
        "is_exported": ref.is_exported,
        "visibility": ref.visibility,
        "is_test_file": ref.is_test_file,
    }


def _function_relation_payload(ref: FunctionRef, relation: Relation) -> dict[str, Any]:
    return {
        **_function_payload(ref),
        "depth": relation.depth,
        "direct": relation.direct,
        "chain": relation.chain,
        "call_sites": relation.call_sites,
    }


def risk_payload(
    catalog: TestCatalog,
    function_id: int,
    *,
    incoming_callers: int,
    transitive_callers: int,
    unresolved_calls: int,
) -> dict[str, Any]:
    pairs = catalog.function_tests.get(function_id, [])
    direct_tests = sum(1 for _, relation in pairs if relation.direct)
    affected_tests = len(pairs)
    factors: list[str] = []
    level = "LOW"
    if incoming_callers >= 10 or transitive_callers >= 25:
        level = "HIGH"
        factors.append("Broad resolved call impact")
    elif (
        incoming_callers >= 3
        or affected_tests >= 3
        or transitive_callers >= 8
        or unresolved_calls > 0
    ):
        level = "MEDIUM"
        factors.append("Moderate resolved call impact or unresolved relationships")
    if affected_tests == 0:
        factors.append("No potentially affected tests were detected")
        if incoming_callers >= 3:
            level = "HIGH"
    else:
        factors.append(f"{affected_tests} potentially affected test(s), {direct_tests} direct")
    if incoming_callers:
        factors.append(f"{incoming_callers} resolved direct caller(s)")
    if transitive_callers:
        factors.append(f"{transitive_callers} transitive caller(s)")
    if unresolved_calls:
        factors.append(f"{unresolved_calls} unresolved call site(s)")
    if not factors:
        factors.append("Localized change with limited detected impact")
    return {
        "level": level,
        "factors": factors,
        "explanation": (
            f"{level} potential change risk based on {incoming_callers} direct caller(s), "
            f"{transitive_callers} transitive caller(s), and {affected_tests} detected test(s). "
            "This is a deterministic static signal, not a probability of defects."
        ),
        "direct_test_count": direct_tests,
        "affected_test_count": affected_tests,
        "covered": affected_tests > 0,
    }


def _transitive_caller_count(
    connection: sqlite3.Connection, repo_id: int, function_id: int, *, depth: int = 5
) -> int:
    rows = connection.execute(
        """
        WITH RECURSIVE callers(id, level) AS (
            SELECT src_symbol_id, 1
            FROM edges
            WHERE repo_id = ? AND kind = 'calls' AND status = 'resolved'
              AND dst_symbol_id = ? AND src_symbol_id IS NOT NULL
            UNION
            SELECT e.src_symbol_id, callers.level + 1
            FROM edges e
            JOIN callers ON e.dst_symbol_id = callers.id
            WHERE e.repo_id = ? AND e.kind = 'calls' AND e.status = 'resolved'
              AND e.src_symbol_id IS NOT NULL AND callers.level < ?
        )
        SELECT COUNT(DISTINCT id) FROM callers
        """,
        (repo_id, function_id, repo_id, depth),
    ).fetchone()
    return int(rows[0]) if rows is not None else 0


def impact_for_functions(
    connection: sqlite3.Connection,
    repo_id: int,
    function_ids: list[int],
    settings: Settings,
    *,
    depth: int = DEFAULT_MAPPING_DEPTH,
) -> dict[str, Any]:
    catalog = get_test_catalog(connection, repo_id, settings, depth=depth)
    repo = get_repository_row(connection, repo_id)
    unique_ids = list(dict.fromkeys(function_ids))[:50]
    functions: list[dict[str, Any]] = []
    test_hits: dict[str, dict[str, Any]] = {}
    uncovered: list[dict[str, Any]] = []
    for function_id in unique_ids:
        ref = catalog.functions.get(function_id)
        if ref is None:
            continue
        incoming = connection.execute(
            """
            SELECT COUNT(DISTINCT src_symbol_id) FROM edges
            WHERE repo_id = ? AND kind = 'calls' AND status = 'resolved'
              AND dst_symbol_id = ?
            """,
            (repo_id, function_id),
        ).fetchone()[0]
        unresolved = connection.execute(
            """
            SELECT COUNT(*) FROM edges
            WHERE repo_id = ? AND kind = 'calls' AND status <> 'resolved'
              AND src_symbol_id = ?
            """,
            (repo_id, function_id),
        ).fetchone()[0]
        impact = function_impact_payload(catalog, function_id)
        transitive_callers = _transitive_caller_count(
            connection, repo_id, function_id
        )
        risk = risk_payload(
            catalog,
            function_id,
            incoming_callers=int(incoming),
            transitive_callers=max(0, transitive_callers - int(incoming)),
            unresolved_calls=int(unresolved),
        )
        entry = {
            "function": _function_payload(ref),
            "risk": risk,
            "impact": impact,
        }
        functions.append(entry)
        if not impact["covered"]:
            uncovered.append(_function_payload(ref))
        for key in ("direct_tests", "transitive_tests"):
            for test in impact[key]:
                existing = test_hits.setdefault(
                    test["id"],
                    {
                        **test,
                        "affected_by": [],
                        "minimum_depth": test["depth"],
                        "direct": test["direct"],
                    },
                )
                existing["affected_by"].append(ref.qualname)
                existing["minimum_depth"] = min(existing["minimum_depth"], test["depth"])
                existing["direct"] = existing["direct"] or test["direct"]
    tests = sorted(
        test_hits.values(),
        key=lambda item: (
            0 if item["direct"] else 1,
            -len(set(item["affected_by"])),
            item["minimum_depth"],
            item["path"].casefold(),
            item["start_line"],
        ),
    )
    overall = "LOW"
    if any(item["risk"]["level"] == "HIGH" for item in functions):
        overall = "HIGH"
    elif any(item["risk"]["level"] == "MEDIUM" for item in functions):
        overall = "MEDIUM"
    if not functions:
        overall = "INSUFFICIENT_EVIDENCE"
    return {
        "repo_id": repo_id,
        "generation": int(repo["index_generation"]),
        "functions": functions,
        "tests": tests,
        "uncovered_functions": uncovered,
        "summary": {
            "function_count": len(functions),
            "affected_test_count": len(tests),
            "direct_test_count": sum(1 for item in tests if item["direct"]),
            "uncovered_function_count": len(uncovered),
            "overall_risk": overall,
            "partial": catalog.truncated,
        },
        "limitations": [
            "Test relationships are static potential coverage derived from resolved call edges, not runtime execution.",
            "Tests were not executed; a selected test is not guaranteed to fail.",
            "Dynamic dispatch, reflection, callbacks and unresolved calls may hide real coverage.",
        ],
    }


def git_test_impact(
    connection: sqlite3.Connection,
    repo_id: int,
    context: GitContext,
    runner: GitRunner,
    settings: Settings,
    *,
    depth: int = DEFAULT_MAPPING_DEPTH,
) -> dict[str, Any]:
    change = analyze_change_impact(
        connection,
        repo_id,
        context,
        runner,
        settings,
        limits=ChangeImpactLimits(max_depth=5, max_nodes=200, max_edges=500),
    )
    catalog = get_test_catalog(connection, repo_id, settings, depth=depth)
    changed_functions: list[dict[str, Any]] = []
    function_ids: list[int] = []
    for file in change["changed_files"]:
        analysis = file["symbol_analysis"]
        path = str(file["path"])
        for key in ("added", "modified", "renamed"):
            for item in analysis.get(key, []):
                if item.get("kind") not in {"function", "method"}:
                    continue
                row = connection.execute(
                    """
                    SELECT s.id FROM symbols s JOIN files f ON f.id = s.file_id
                    WHERE s.repo_id = ? AND f.rel_path = ? AND s.qualname = ?
                      AND s.kind IN ('function','method')
                    ORDER BY ABS(s.start_line - ?), s.id LIMIT 1
                    """,
                    (repo_id, path, item["qualname"], int(item["start_line"])),
                ).fetchone()
                symbol_id = int(row["id"]) if row is not None else None
                entry = {
                    "path": path,
                    "change": key,
                    "name": item["name"],
                    "qualname": item["qualname"],
                    "start_line": item["start_line"],
                    "end_line": item["end_line"],
                    "symbol_id": symbol_id,
                    "risk": {
                        "level": "INSUFFICIENT_EVIDENCE",
                        "factors": ["The changed function is not present in the current index"],
                        "explanation": "Re-index before relying on function-level test impact.",
                        "covered": False,
                        "affected_test_count": 0,
                        "direct_test_count": 0,
                    },
                }
                changed_functions.append(entry)
                if symbol_id is not None:
                    function_ids.append(symbol_id)
        for item in analysis.get("deleted", []):
            if item.get("kind") not in {"function", "method"}:
                continue
            changed_functions.append(
                {
                    "path": path,
                    "change": "deleted",
                    "name": item["name"],
                    "qualname": item["qualname"],
                    "start_line": item["start_line"],
                    "end_line": item["end_line"],
                    "symbol_id": None,
                    "risk": {
                        "level": "INSUFFICIENT_EVIDENCE",
                        "factors": ["The function was deleted; current call edges cannot select tests"],
                        "explanation": "File-level impact is required for a deleted function.",
                        "covered": False,
                        "affected_test_count": 0,
                        "direct_test_count": 0,
                    },
                }
            )
    impact = impact_for_functions(
        connection, repo_id, function_ids, settings, depth=depth
    )
    by_symbol = {item["function"]["id"]: item for item in impact["functions"]}
    for entry in changed_functions:
        if entry["symbol_id"] in by_symbol:
            entry["risk"] = by_symbol[entry["symbol_id"]]["risk"]
            entry["affected_test_ids"] = [
                test["id"]
                for test in impact["tests"]
                if entry["qualname"] in test["affected_by"]
            ]
        else:
            entry["affected_test_ids"] = []
    uncovered = list(impact["uncovered_functions"])
    overall = "LOW"
    for entry in changed_functions:
        level = entry["risk"]["level"]
        if level == "HIGH":
            overall = "HIGH"
            break
        if level == "MEDIUM" and overall != "HIGH":
            overall = "MEDIUM"
        if level == "INSUFFICIENT_EVIDENCE" and overall == "LOW":
            overall = "INSUFFICIENT_EVIDENCE"
    return {
        **impact,
        "changed_functions": changed_functions,
        "uncovered_functions": uncovered,
        "tests": impact["tests"],
        "summary": {
            **impact["summary"],
            "changed_function_count": len(changed_functions),
            "overall_risk": overall,
        },
        "git": change["git"],
        "freshness": change["freshness"],
        "changed_files": change["changed_files"],
        "limitations": [
            *impact["limitations"],
            "Changed functions are compared against HEAD; deleted functions cannot be mapped through current call edges.",
            "Freshness follows the existing Git change-impact check.",
        ],
    }
