"""Function-level call extraction, resolution, API and impact behaviour."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.connection import connect
from tests.helpers import import_and_scan, wait_for_scan
from tests.test_incremental_indexing import query, rescan


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def call_rows(settings: Settings, repo_id: int) -> list[sqlite3.Row]:
    return query(
        settings,
        """
        SELECT e.id, e.status, e.target_specifier, e.confidence, e.resolution,
               e.reason, e.line, e.col,
               sf.rel_path AS src_path, df.rel_path AS dst_path,
               ss.qualname AS src_qualname, ds.id AS dst_symbol_id,
               ds.qualname AS dst_qualname
        FROM edges e
        JOIN files sf ON sf.id = e.src_file_id
        LEFT JOIN files df ON df.id = e.dst_file_id
        LEFT JOIN symbols ss ON ss.id = e.src_symbol_id
        LEFT JOIN symbols ds ON ds.id = e.dst_symbol_id
        WHERE e.repo_id = ? AND e.kind = 'calls'
        ORDER BY sf.rel_path, e.line, e.id
        """,
        (repo_id,),
    )


def function_by_name(client: TestClient, repo_id: int, name: str) -> dict:
    payload = client.get(
        f"/api/v1/repos/{repo_id}/functions", params={"q": name}
    ).json()
    matches = [item for item in payload["functions"] if item["name"] == name]
    assert matches, payload
    return matches[0]


def build_call_repo(root: Path) -> None:
    write(
        root,
        "lib/calc.py",
        """
def apply_discount(value):
    return value


def calculate_total(value):
    return apply_discount(value)
""".lstrip(),
    )
    write(
        root,
        "main.py",
        """
from lib.calc import calculate_total


def process_order(value):
    return calculate_total(value)


def main():
    return process_order(1)
""".lstrip(),
    )
    write(
        root,
        "web/calc.ts",
        "export function total(value: number): number {\n  return value;\n}\n",
    )
    write(
        root,
        "web/checkout.ts",
        (
            'import { total } from "./calc";\n\n'
            "export function checkout(value: number): number {\n"
            "  return total(value);\n"
            "}\n"
        ),
    )
    write(
        root,
        "web/model.js",
        (
            "export class Cart {\n"
            "  run() { return this.total(); }\n"
            "  total() { return 1; }\n"
            "}\n"
            "export function recurse(n) { return recurse(n - 1); }\n"
        ),
    )


def test_cross_file_same_file_method_and_recursive_calls(
    client: TestClient, tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "calls"
    build_call_repo(root)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])

    rows = call_rows(settings, repo_id)
    resolved = {
        (row["src_path"], row["src_qualname"], row["dst_path"], row["dst_qualname"])
        for row in rows
        if row["status"] == "resolved"
    }
    assert ("lib/calc.py", "calculate_total", "lib/calc.py", "apply_discount") in resolved
    assert ("main.py", "process_order", "lib/calc.py", "calculate_total") in resolved
    assert ("web/checkout.ts", "checkout", "web/calc.ts", "total") in resolved
    assert ("web/model.js", "Cart.run", "web/model.js", "Cart.total") in resolved
    assert ("web/model.js", "recurse", "web/model.js", "recurse") in resolved

    graph = client.get(
        f"/api/v1/repos/{repo_id}/functions/"
        f"{function_by_name(client, repo_id, 'apply_discount')['id']}/graph",
        params={"depth": 3},
    )
    assert graph.status_code == 200, graph.text
    nodes = {(item["qualname"], item["depth"]) for item in graph.json()["nodes"]}
    assert ("apply_discount", 0) in nodes
    assert ("calculate_total", 1) in nodes
    assert ("process_order", 2) in nodes
    assert ("main", 3) in nodes

    impact = client.get(
        f"/api/v1/repos/{repo_id}/functions/"
        f"{function_by_name(client, repo_id, 'apply_discount')['id']}/impact",
        params={"depth": 5},
    ).json()
    affected = [(item["qualname"], item["depth"], item["direct"]) for item in impact["affected_functions"]]
    assert affected == [
        ("calculate_total", 1, True),
        ("process_order", 2, False),
        ("main", 3, False),
    ]
    assert impact["summary"]["direct_count"] == 1
    assert impact["summary"]["transitive_count"] == 2
    assert "lib/calc.py" in impact["affected_files"]
    assert "main.py" in impact["affected_files"]


def test_unresolved_shadowed_and_dynamic_calls_are_not_resolved_edges(
    client: TestClient, tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "unresolved"
    write(
        root,
        "app.py",
        """
def helper():
    return 1


def missing():
    return does_not_exist()


def dynamic(obj):
    return obj.method()


def shadowed(helper):
    return helper()


def real_caller():
    return helper()
""".lstrip(),
    )
    repo = import_and_scan(client, root)
    rows = call_rows(settings, int(repo["id"]))
    by_caller = {str(row["src_qualname"]): row for row in rows if row["src_qualname"]}

    assert by_caller["missing"]["status"] == "unresolved"
    assert by_caller["missing"]["dst_symbol_id"] is None
    assert by_caller["dynamic"]["status"] == "unresolved"
    assert by_caller["shadowed"]["status"] == "unresolved"
    assert "shadows" in str(by_caller["shadowed"]["reason"])
    assert by_caller["real_caller"]["status"] == "resolved"
    assert by_caller["real_caller"]["dst_qualname"] == "helper"

    graph = client.get(
        f"/api/v1/repos/{repo['id']}/functions/"
        f"{function_by_name(client, int(repo['id']), 'missing')['id']}/graph"
    ).json()
    assert graph["edges"] == []
    assert [item["callee"] for item in graph["unresolved_calls"]] == ["does_not_exist"]


def test_incremental_callee_change_and_function_rename(
    client: TestClient, tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "incremental-calls"
    write(root, "a.py", "def target():\n    return 1\n")
    write(root, "b.py", "from a import target\n\ndef caller():\n    return target()\n")
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    first = call_rows(settings, repo_id)
    assert first[0]["status"] == "resolved"
    old_target_id = int(first[0]["dst_symbol_id"])

    write(root, "a.py", "def target():\n    return 2\n\ndef extra():\n    return 3\n")
    rescan(client, repo_id)
    after_modify = call_rows(settings, repo_id)
    assert after_modify[0]["status"] == "resolved"
    assert after_modify[0]["dst_qualname"] == "target"
    assert int(after_modify[0]["dst_symbol_id"]) != old_target_id

    write(root, "a.py", "def renamed():\n    return 2\n")
    rescan(client, repo_id)
    after_rename = call_rows(settings, repo_id)
    assert after_rename[0]["status"] == "unresolved"
    assert after_rename[0]["dst_symbol_id"] is None
    assert after_rename[0]["target_specifier"] == "target"

    write(root, "b.py", "from a import renamed\n\ndef caller():\n    return renamed()\n")
    rescan(client, repo_id)
    after_import = call_rows(settings, repo_id)
    assert after_import[0]["status"] == "resolved"
    assert after_import[0]["dst_qualname"] == "renamed"


def test_call_graph_api_validation_limits_and_isolation(
    client: TestClient, tmp_path: Path
) -> None:
    first_root = tmp_path / "first"
    build_call_repo(first_root)
    first = import_and_scan(client, first_root)
    second_root = tmp_path / "second"
    write(second_root, "other.py", "def unrelated():\n    return 1\n")
    second = import_and_scan(client, second_root)

    first_id = int(first["id"])
    second_id = int(second["id"])
    seed = function_by_name(client, first_id, "apply_discount")

    assert client.get(f"/api/v1/repos/{first_id}/functions/999999").status_code == 404
    assert client.get("/api/v1/repos/999999/functions").status_code == 404
    stale = client.get(
        f"/api/v1/repos/{first_id}/functions/{seed['id']}",
        params={"generation": 999},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "stale_generation"

    limited = client.get(
        f"/api/v1/repos/{first_id}/functions/{seed['id']}/graph",
        params={"depth": 1, "max_nodes": 1, "max_edges": 1},
    ).json()
    assert limited["meta"]["node_limit"] == 1
    assert len(limited["nodes"]) == 1
    assert limited["meta"]["limited"] is True

    # A function id from another repository must not leak that repository's graph.
    foreign = function_by_name(client, second_id, "unrelated")
    cross = client.get(
        f"/api/v1/repos/{first_id}/functions/{foreign['id']}/graph"
    )
    assert cross.status_code == 404
    assert cross.json()["error"]["code"] == "function_not_found"


def test_empty_call_graph_and_recursive_cycle(
    client: TestClient, tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "cycles"
    write(root, "cycles.py", "def a():\n    return b()\n\ndef b():\n    return a()\n\ndef leaf():\n    return 1\n")
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])

    leaf = function_by_name(client, repo_id, "leaf")
    graph = client.get(f"/api/v1/repos/{repo_id}/functions/{leaf['id']}/graph").json()
    assert graph["nodes"][0]["qualname"] == "leaf"
    assert graph["edges"] == []
    assert graph["unresolved_calls"] == []

    seed = function_by_name(client, repo_id, "a")
    cyclic = client.get(
        f"/api/v1/repos/{repo_id}/functions/{seed['id']}/graph",
        params={"depth": 5, "direction": "both"},
    ).json()
    assert {item["qualname"] for item in cyclic["nodes"]} == {"a", "b"}
    assert len(cyclic["nodes"]) == 2

    impact = client.get(
        f"/api/v1/repos/{repo_id}/functions/{seed['id']}/impact",
        params={"depth": 5},
    ).json()
    assert [item["qualname"] for item in impact["affected_functions"]] == ["b"]
    assert impact["summary"]["direct_count"] == 1


def test_deleted_caller_file_removes_its_call_edges(
    client: TestClient, tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "deleted-caller"
    write(root, "a.py", "def target():\n    return 1\n")
    write(root, "b.py", "from a import target\n\ndef caller():\n    return target()\n")
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    assert call_rows(settings, repo_id)

    (root / "b.py").unlink()
    rescan(client, repo_id)
    assert call_rows(settings, repo_id) == []


def test_cancelled_scan_keeps_published_call_edges(
    client: TestClient, tmp_path: Path, settings: Settings, monkeypatch
) -> None:
    from app.indexer import service as service_module
    from tests.test_scan_cancellation import Gate, pause_call, start_scan, wait_idle, wait_terminal

    root = tmp_path / "cancel-calls"
    write(root, "a.py", "def target():\n    return 1\n")
    write(root, "b.py", "from a import target\n\ndef caller():\n    return target()\n")
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    before = [dict(row) for row in call_rows(settings, repo_id)]

    gate = Gate()
    pause_call(monkeypatch, service_module, "observe_file", gate)
    run_id = start_scan(client, repo_id)
    assert gate.entered.wait(15)
    accepted = client.post(
        f"/api/v1/repos/{repo_id}/scan/cancel", json={"run_id": run_id}
    )
    assert accepted.status_code == 202
    gate.release.set()
    wait_idle(repo_id)
    assert wait_terminal(client, repo_id)["status"] == "cancelled"
    assert [dict(row) for row in call_rows(settings, repo_id)] == before
