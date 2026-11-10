"""Graph construction, filters, limits, neighborhood and API contract tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from tests.helpers import import_and_scan, wait_for_scan


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def build_graph_repo(tmp_path: Path) -> Path:
    root = tmp_path / "graph-repo"
    write(root, "a.py", "from b import x\nimport json\n")
    write(root, "b.py", "from c import y\n")
    write(root, "c.py", "from a import z\n")
    write(root, "dup.py", "from b import x\nfrom b import y\n")
    write(root, "isolated.py", "def alone():\n    return 1\n")
    write(root, "ext_only.py", "import requests\n")
    write(root, "pkg/__init__.py", "")
    write(root, "pkg/unresolved.py", "from pkg.missing import thing\n")
    write(root, "pkg/amb.py", "import shared\n")
    write(root, "shared.py", "VALUE = 1\n")
    write(root, "src/shared.py", "VALUE = 2\n")
    write(root, "web/app.ts", 'import helper from "./util";\nimport missing from "./missing";\nimport React from "react";\n')
    write(root, "web/util.ts", "export default function helper() { return 1; }\n")
    return root


def node_by_path(payload: dict, path: str) -> dict:
    return next(node for node in payload["nodes"] if node["path"] == path)


def edge_pair(edge: dict) -> tuple[int, int]:
    return (edge["source"], edge["target"])


def test_graph_overview_and_statistics(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    response = client.get(f"/api/v1/repos/{repo['id']}/graph")

    assert response.status_code == 200
    payload = response.json()

    assert payload["meta"]["total_nodes"] == 13
    assert payload["meta"]["total_edges"] == 5
    assert payload["meta"]["returned_nodes"] == 13
    assert payload["meta"]["returned_edges"] == 5
    assert payload["meta"]["limited"] is False

    stats = payload["statistics"]
    assert stats["files"] == 13
    assert stats["resolved_pairs"] == 5
    assert stats["resolved_imports"] == 6  # duplicate imports count individually
    assert stats["isolated_files"] == 7
    assert stats["weak_components"] == 9
    assert stats["largest_component"] == 4
    assert stats["external_imports"] == 3
    assert stats["unresolved_imports"] == 2
    assert stats["ambiguous_imports"] == 1

    b = node_by_path(payload, "b.py")
    assert (b["in_degree"], b["out_degree"]) == (2, 1)
    assert node_by_path(payload, "isolated.py")["is_isolated"] is True
    assert node_by_path(payload, "ext_only.py")["external_imports"] == 1

    assert all(edge["status"] == "resolved" for edge in payload["edges"])
    assert str(tmp_path) not in response.text


def test_only_resolved_local_edges_are_drawn(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    payload = client.get(f"/api/v1/repos/{repo['id']}/graph").json()

    paths = {(edge["source_path"], edge["target_path"]) for edge in payload["edges"]}
    assert ("a.py", "b.py") in paths
    assert ("b.py", "c.py") in paths
    assert ("c.py", "a.py") in paths
    assert ("dup.py", "b.py") in paths
    assert ("web/app.ts", "web/util.ts") in paths

    drawn_sources = {edge["source_path"] for edge in payload["edges"]}
    assert "ext_only.py" not in drawn_sources
    assert "pkg/unresolved.py" not in drawn_sources
    assert "pkg/amb.py" not in drawn_sources
    assert len(payload["edges"]) == 5


def test_duplicate_imports_aggregate_on_one_edge(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    payload = client.get(f"/api/v1/repos/{repo['id']}/graph").json()

    duplicate = next(
        edge for edge in payload["edges"] if edge["source_path"] == "dup.py"
    )
    assert duplicate["target_path"] == "b.py"
    assert duplicate["import_count"] == 2
    assert len(duplicate["imports"]) == 2
    assert {item["imported_name"] for item in duplicate["imports"]} == {"x", "y"}


def test_stable_node_and_edge_ids(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    first = client.get(f"/api/v1/repos/{repo['id']}/graph").json()
    second = client.get(f"/api/v1/repos/{repo['id']}/graph").json()

    assert [node["id"] for node in first["nodes"]] == [node["id"] for node in second["nodes"]]
    assert [edge["id"] for edge in first["edges"]] == [edge["id"] for edge in second["edges"]]
    for edge in first["edges"]:
        assert edge["id"] == f"e:{edge['source']}:{edge['target']}"


def test_filters_by_directory_language_extension_and_query(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/graph"

    web = client.get(base, params={"directory": "web"}).json()
    assert {node["path"] for node in web["nodes"]} == {"web/app.ts", "web/util.ts"}
    assert len(web["edges"]) == 1

    python_only = client.get(base, params={"language": "python"}).json()
    assert all(node["language"] == "python" for node in python_only["nodes"])
    assert len(python_only["nodes"]) == 11

    typescript = client.get(base, params={"ext": "ts"}).json()
    assert {node["path"] for node in typescript["nodes"]} == {"web/app.ts", "web/util.ts"}

    searched = client.get(base, params={"q": "app.ts"}).json()
    assert [node["path"] for node in searched["nodes"]] == ["web/app.ts"]

    root_only = client.get(base, params={"directory": "."}).json()
    assert {node["path"] for node in root_only["nodes"]} == {
        "a.py",
        "b.py",
        "c.py",
        "dup.py",
        "ext_only.py",
        "isolated.py",
        "shared.py",
    }

    connected = client.get(base, params={"include_isolated": "false"}).json()
    assert connected["meta"]["total_nodes"] == 6
    assert len(connected["edges"]) == 5


def test_graph_limits_and_metadata(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/graph"

    payload = client.get(base, params={"max_nodes": 3, "max_edges": 1}).json()

    assert len(payload["nodes"]) == 3
    assert len(payload["edges"]) == 1
    assert payload["meta"]["limited"] is True
    assert payload["meta"]["omitted_nodes"] == 10
    assert payload["meta"]["omitted_edges"] >= 1
    assert payload["meta"]["node_limit"] == 3
    assert payload["meta"]["suggestion"]


def test_nodes_and_edges_pagination(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/graph"

    first = client.get(f"{base}/nodes", params={"limit": 3, "offset": 0}).json()
    second = client.get(f"{base}/nodes", params={"limit": 3, "offset": 3}).json()
    assert first["total"] == 13
    assert len(first["nodes"]) == 3
    assert [node["path"] for node in first["nodes"]] != [node["path"] for node in second["nodes"]]

    edges = client.get(f"{base}/edges", params={"limit": 2, "offset": 0}).json()
    assert edges["total"] == 5
    assert len(edges["edges"]) == 2
    assert edges["status"] == "resolved"


def test_graph_search_and_node_details(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/graph"

    search = client.get(f"{base}/search", params={"q": "util"}).json()
    assert search["total"] == 1
    assert search["nodes"][0]["path"] == "web/util.ts"

    overview = client.get(base).json()
    b = node_by_path(overview, "b.py")
    details = client.get(f"{base}/nodes/{b['id']}").json()["node"]

    assert details["path"] == "b.py"
    assert details["incoming_files"] == ["a.py", "dup.py"]
    assert details["outgoing_files"] == ["c.py"]
    assert details["in_degree"] == 2
    assert details["out_degree"] == 1

    ext_only = node_by_path(overview, "ext_only.py")
    ext_details = client.get(f"{base}/nodes/{ext_only['id']}").json()["node"]
    assert ext_details["non_resolved"][0]["status"] == "external"

    assert client.get(f"{base}/nodes/999999").status_code == 404


def test_neighborhood_and_direction(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/graph"
    overview = client.get(base).json()
    b = node_by_path(overview, "b.py")

    both = client.get(
        f"{base}/neighborhood", params={"file_id": b["id"], "depth": 1, "direction": "both"}
    ).json()
    assert {node["path"] for node in both["nodes"]} == {"a.py", "b.py", "c.py", "dup.py"}
    assert len(both["edges"]) == 4
    assert both["meta"]["total_reachable"] == 3

    outbound = client.get(
        f"{base}/neighborhood",
        params={"file_id": b["id"], "depth": 1, "direction": "outbound"},
    ).json()
    assert {node["path"] for node in outbound["nodes"]} == {"b.py", "c.py"}

    inbound = client.get(
        f"{base}/neighborhood",
        params={"file_id": b["id"], "depth": 1, "direction": "inbound"},
    ).json()
    assert {node["path"] for node in inbound["nodes"]} == {"a.py", "b.py", "dup.py"}

    limited = client.get(
        f"{base}/neighborhood",
        params={"file_id": b["id"], "depth": 2, "max_nodes": 50, "max_edges": 1},
    ).json()
    assert limited["meta"]["limited"] is True
    assert len(limited["edges"]) == 1


def test_empty_graph_repository(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "empty-graph"
    write(root, "only.py", "def solo():\n    return 1\n")
    repo = import_and_scan(client, root)

    payload = client.get(f"/api/v1/repos/{repo['id']}/graph").json()
    assert len(payload["nodes"]) == 1
    assert payload["edges"] == []
    assert payload["statistics"]["resolved_pairs"] == 0
    assert payload["statistics"]["isolated_files"] == 1


def test_graph_cache_invalidates_after_rescan(client: TestClient, tmp_path: Path) -> None:
    root = build_graph_repo(tmp_path)
    repo = import_and_scan(client, root)
    before = client.get(f"/api/v1/repos/{repo['id']}/graph").json()

    write(root, "new.py", "from a import x\n")
    assert client.post(f"/api/v1/repos/{repo['id']}/index").status_code == 202
    wait_for_scan(client, repo["id"])

    after = client.get(f"/api/v1/repos/{repo['id']}/graph").json()
    assert after["generation"] > before["generation"]
    assert len(after["nodes"]) == len(before["nodes"]) + 1
    assert any(edge["source_path"] == "new.py" for edge in after["edges"])


def test_graph_validation(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_graph_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/graph"

    assert client.get(base, params={"directory": "../outside"}).status_code == 400
    assert client.get(base, params={"max_nodes": 0}).status_code == 422
    assert client.get(base, params={"max_nodes": 501}).status_code == 422
    assert client.get(f"{base}/edges", params={"status": "external"}).status_code == 422
    assert client.get(f"{base}/search", params={"q": ""}).status_code == 422
    assert client.get(f"{base}/neighborhood", params={"file_id": 999999}).status_code == 404
    assert client.get("/api/v1/repos/9999/graph").status_code == 404
