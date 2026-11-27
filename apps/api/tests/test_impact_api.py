"""Transitive impact analysis: reverse dependencies, symbols, tests and bounds."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.analysis.impact import _score
from tests.helpers import import_and_scan, wait_for_scan


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def build_impact_repo(tmp_path: Path) -> Path:
    root = tmp_path / "impact-repo"
    write(
        root,
        "core.py",
        "def calculate(value):\n"
        "    return value + 1\n"
        "\n"
        "class Engine:\n"
        "    pass\n",
    )
    write(
        root,
        "a.py",
        "from core import calculate\n"
        "def use():\n"
        "    return calculate(1)\n",
    )
    write(
        root,
        "b.py",
        "from a import use\n"
        "def deeper():\n"
        "    return use()\n",
    )
    write(
        root,
        "c.py",
        "from b import deeper\n"
        "def indirect():\n"
        "    return deeper()\n",
    )
    write(
        root,
        "a_test.py",
        "from a import use\n"
        "def test_use():\n"
        "    assert use() == 2\n",
    )
    write(
        root,
        "tests/test_core.py",
        "from core import calculate\n"
        "def test_calculate():\n"
        "    assert calculate(1) == 2\n",
    )
    write(
        root,
        "tests/test_b.py",
        "from b import deeper\n"
        "def test_deeper():\n"
        "    assert deeper() == 2\n",
    )
    write(root, "unresolved.py", "from missing import nope\n")
    return root


def impact(client: TestClient, repo_id: int, path: str, **params) -> dict:
    response = client.get(
        f"/api/v1/repos/{repo_id}/impact", params={"path": path, **params}
    )
    assert response.status_code == 200, response.text
    return response.json()


def paths(items: list[dict]) -> list[str]:
    return [item["path"] for item in items]


def test_direct_and_transitive_dependencies(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_impact_repo(tmp_path))
    payload = impact(client, repo["id"], "core.py")

    assert payload["path"] == "core.py"
    assert set(paths(payload["direct_dependents"])) == {"a.py", "tests/test_core.py"}
    assert set(paths(payload["indirect_dependents"])) == {
        "a_test.py",
        "b.py",
        "c.py",
        "tests/test_b.py",
    }
    assert payload["summary"]["direct_count"] == 2
    assert payload["summary"]["indirect_count"] == 4
    assert payload["summary"]["max_depth_reached"] == 3
    current = client.get(f"/api/v1/repos/{repo['id']}").json()
    assert payload["generation"] == current["index_generation"]

    by_path = {item["path"]: item for item in payload["indirect_dependents"]}
    assert by_path["b.py"]["depth"] == 2
    assert by_path["c.py"]["depth"] == 3
    assert by_path["a_test.py"]["depth"] == 2
    assert by_path["b.py"]["dependency_chain"] == ["core.py", "a.py", "b.py"]
    assert by_path["c.py"]["dependency_chain"] == [
        "core.py",
        "a.py",
        "b.py",
        "c.py",
    ]
    assert by_path["b.py"]["dependency_target"] == "a.py"


def test_resolved_imports_and_unresolved_exclusion(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_impact_repo(tmp_path))
    payload = impact(client, repo["id"], "core.py")

    all_paths = {
        item["path"]
        for item in [*payload["direct_dependents"], *payload["indirect_dependents"]]
    }
    assert "unresolved.py" not in all_paths
    assert "unresolved.py" not in paths(payload["nodes"])
    assert all(edge["status"] == "resolved" for edge in payload["edges"])
    assert any("resolved local import" in item for item in payload["limitations"])


def test_symbol_level_analysis_is_explicit(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_impact_repo(tmp_path))
    symbols = client.get(
        f"/api/v1/repos/{repo['id']}/symbols", params={"path": "core.py"}
    ).json()["symbols"]
    calculate = next(item for item in symbols if item["name"] == "calculate")
    payload = impact(client, repo["id"], "core.py", symbol_id=calculate["id"])

    assert payload["selected_symbol"]["name"] == "calculate"
    assert payload["summary"]["symbol_related_count"] == 2
    direct = {item["path"]: item for item in payload["direct_dependents"]}
    assert direct["a.py"]["symbol_match"] is True
    assert direct["tests/test_core.py"]["symbol_match"] is True
    assert direct["a.py"]["relationship"] == "direct_symbol_name_import"
    assert direct["a.py"]["imported_names"] == ["calculate"]
    indirect = {item["path"]: item for item in payload["indirect_dependents"]}
    assert indirect["b.py"]["symbol_match"] is False
    assert indirect["b.py"]["relationship"] == "indirect_file_import"
    assert any("not a call graph" in item for item in payload["limitations"])


def test_test_candidates_are_heuristics(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_impact_repo(tmp_path))
    payload = impact(client, repo["id"], "core.py")

    found = {item["path"]: item for item in payload["test_candidates"]}
    assert set(found) == {"a_test.py", "tests/test_b.py", "tests/test_core.py"}
    assert payload["summary"]["test_count"] == 3
    assert all(item["is_test"] is True for item in found.values())
    assert all(item["test_reasons"] for item in found.values())
    assert "not evidence" in " ".join(payload["limitations"]).lower()


def test_impact_ranking_is_explainable_and_deterministic(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_impact_repo(tmp_path))
    first = impact(client, repo["id"], "core.py")
    second = impact(client, repo["id"], "core.py")

    assert paths(first["direct_dependents"]) == paths(second["direct_dependents"])
    assert paths(first["indirect_dependents"]) == paths(second["indirect_dependents"])
    assert [item["score"] for item in first["indirect_dependents"]] == [
        item["score"] for item in second["indirect_dependents"]
    ]
    for item in [*first["direct_dependents"], *first["indirect_dependents"]]:
        assert 0 <= item["score"] <= 100
        assert item["score_factors"]
        assert "not probabilities" in first["summary"]["ranking_note"]
    assert first["direct_dependents"][0]["score"] >= first["indirect_dependents"][0]["score"]


def test_depth_and_node_limits(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_impact_repo(tmp_path))

    shallow = impact(client, repo["id"], "core.py", depth=1)
    assert {item["path"] for item in shallow["direct_dependents"]} == {
        "a.py",
        "tests/test_core.py",
    }
    assert shallow["indirect_dependents"] == []
    assert shallow["summary"]["max_depth_reached"] == 1

    bounded = impact(client, repo["id"], "core.py", max_nodes=2)
    assert len(bounded["nodes"]) == 2
    assert bounded["meta"]["limited"] is True
    assert bounded["meta"]["truncated_nodes"] is True
    assert bounded["meta"]["discovery_truncated"] is False
    assert bounded["meta"]["returned_nodes"] == 2
    assert bounded["summary"]["affected_count"] == 1
    assert bounded["summary"]["affected_total"] == 6
    assert bounded["summary"]["partial"] is True
    assert bounded["summary"]["truncated"] is True
    assert bounded["meta"]["suggestion"]
    assert bounded["summary"]["direct_available"] == 2


def test_large_chain_is_bounded(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "large-impact"
    write(root, "n00.py", "def f():\n    return 0\n")
    for index in range(1, 30):
        write(
            root,
            f"n{index:02d}.py",
            f"from n{index - 1:02d} import f\ndef f{index}():\n    return f()\n",
        )
    repo = import_and_scan(client, root)
    payload = impact(client, repo["id"], "n00.py", max_nodes=5, depth=10)

    assert len(payload["nodes"]) == 5
    assert payload["meta"]["limited"] is True
    assert payload["meta"]["truncated_nodes"] is True
    assert payload["meta"]["discovery_truncated"] is False
    assert payload["summary"]["affected_count"] == 4
    assert payload["summary"]["affected_total"] == 10
    assert payload["summary"]["partial"] is True
    assert all(item["depth"] <= 10 for item in payload["indirect_dependents"])


def test_cycle_detection_and_termination(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "cycle-impact"
    write(root, "cycle_a.py", "from cycle_b import b\ndef a():\n    return b()\n")
    write(root, "cycle_b.py", "from cycle_a import a\ndef b():\n    return a()\n")
    repo = import_and_scan(client, root)
    payload = impact(client, repo["id"], "cycle_a.py", depth=10)

    assert paths(payload["direct_dependents"]) == ["cycle_b.py"]
    assert payload["summary"]["cycle_detected"] is True
    assert payload["cycle_groups"] == [["cycle_a.py", "cycle_b.py"]]
    assert all(item["in_cycle"] is True for item in payload["nodes"])
    assert len(payload["nodes"]) == 2


def test_cross_repository_isolation(client: TestClient, tmp_path: Path) -> None:
    first = import_and_scan(client, build_impact_repo(tmp_path))
    other_root = tmp_path / "other-impact"
    write(other_root, "other_core.py", "def other():\n    return 1\n")
    write(other_root, "other_dep.py", "from other_core import other\n")
    import_and_scan(client, other_root)

    payload = impact(client, first["id"], "core.py")
    all_paths = {
        item["path"]
        for item in [*payload["direct_dependents"], *payload["indirect_dependents"]]
    }
    assert "other_dep.py" not in all_paths
    assert "other_core.py" not in all_paths
    assert str(tmp_path) not in str(payload)


def test_generation_change_invalidates_cached_graph(
    client: TestClient, tmp_path: Path
) -> None:
    root = build_impact_repo(tmp_path)
    repo = import_and_scan(client, root)
    before = impact(client, repo["id"], "core.py")

    write(root, "new_dep.py", "from core import calculate\ndef new():\n    return calculate(0)\n")
    assert client.post(f"/api/v1/repos/{repo['id']}/index").status_code == 202
    wait_for_scan(client, repo["id"])

    after = impact(client, repo["id"], "core.py")
    assert after["generation"] > before["generation"]
    assert "new_dep.py" in paths(after["direct_dependents"])
    assert "new_dep.py" not in paths(before["direct_dependents"])


def test_validation_and_missing_targets(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_impact_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/impact"

    assert client.get(base, params={"path": "missing.py"}).status_code == 404
    assert client.get(base, params={"path": "../outside.py"}).status_code == 400
    assert client.get(base, params={"path": "core.py", "depth": 0}).status_code == 422
    assert client.get(base, params={"path": "core.py", "depth": 11}).status_code == 422
    assert client.get(base, params={"path": "core.py", "max_nodes": 501}).status_code == 422
    assert client.get("/api/v1/repos/9999/impact", params={"path": "core.py"}).status_code == 404

    a_symbols = client.get(
        f"/api/v1/repos/{repo['id']}/symbols", params={"path": "a.py"}
    ).json()["symbols"]
    use = next(item for item in a_symbols if item["name"] == "use")
    wrong_file = client.get(
        base, params={"path": "core.py", "symbol_id": use["id"]}
    )
    assert wrong_file.status_code == 404
    assert wrong_file.json()["error"]["code"] == "impact_symbol_not_found"


def test_self_dependency_does_not_fake_truncation(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "self-impact"
    write(root, "selfdep.py", "import selfdep\n\ndef f():\n    return 1\n")
    repo = import_and_scan(client, root)

    payload = impact(client, repo["id"], "selfdep.py")

    assert payload["summary"]["direct_count"] == 0
    assert payload["summary"]["direct_available"] == 0
    assert payload["summary"]["affected_count"] == 0
    assert payload["summary"]["affected_total"] == 0
    assert payload["summary"]["truncated"] is False
    assert payload["meta"]["limited"] is False
    assert payload["meta"]["truncated_nodes"] is False
    assert payload["summary"]["cycle_detected"] is True
    assert payload["cycle_groups"] == [["selfdep.py"]]
    assert payload["nodes"][0]["in_cycle"] is True
    assert len([edge for edge in payload["edges"] if edge["source_path"] == "selfdep.py"]) == 1


def test_self_dependency_with_real_dependent(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "self-plus-dep"
    write(root, "selfdep.py", "import selfdep\n\ndef f():\n    return 1\n")
    write(root, "dep.py", "from selfdep import f\n")
    repo = import_and_scan(client, root)

    payload = impact(client, repo["id"], "selfdep.py")

    assert paths(payload["direct_dependents"]) == ["dep.py"]
    assert payload["summary"]["direct_count"] == 1
    assert payload["summary"]["direct_available"] == 1
    assert payload["summary"]["affected_total"] == 1
    assert payload["summary"]["truncated"] is False
    assert payload["meta"]["limited"] is False
    assert payload["meta"]["truncated_nodes"] is False
    assert payload["cycle_groups"] == [["selfdep.py"]]
    assert payload["nodes"][0]["in_cycle"] is True
    assert payload["direct_dependents"][0]["in_cycle"] is False


def test_ambiguous_symbol_names_are_reported_without_unique_bonus(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "ambiguous-symbols"
    write(
        root,
        "mod.py",
        "def dup():\n    return 1\n\ndef dup():\n    return 2\n",
    )
    write(root, "dep.py", "from mod import dup\n")
    write(root, "unique_mod.py", "def unique():\n    return 3\n")
    write(root, "unique_dep.py", "from unique_mod import unique\n")
    repo = import_and_scan(client, root)

    file_level = impact(client, repo["id"], "mod.py")
    file_level_score = file_level["direct_dependents"][0]["score"]
    symbols = client.get(
        f"/api/v1/repos/{repo['id']}/symbols", params={"path": "mod.py"}
    ).json()["symbols"]
    assert [item["name"] for item in symbols] == ["dup", "dup"]

    for symbol in symbols:
        payload = impact(client, repo["id"], "mod.py", symbol_id=symbol["id"])
        assert payload["selected_symbol_ambiguous"] is True
        assert payload["selected_symbol_duplicate_count"] == 2
        dependent = payload["direct_dependents"][0]
        assert dependent["symbol_match"] is False
        assert dependent["symbol_match_ambiguous"] is True
        assert dependent["relationship"] == "direct_symbol_name_ambiguous"
        assert "ambiguous" in dependent["symbol_match_reason"]
        assert not any("+15" in factor for factor in dependent["score_factors"])
        assert dependent["score"] == file_level_score
        assert payload["summary"]["ambiguous_symbol_match_count"] == 1
        assert payload["summary"]["symbol_related_count"] == 0

    unique_symbols = client.get(
        f"/api/v1/repos/{repo['id']}/symbols", params={"path": "unique_mod.py"}
    ).json()["symbols"]
    unique = next(item for item in unique_symbols if item["name"] == "unique")
    unique_payload = impact(
        client, repo["id"], "unique_mod.py", symbol_id=unique["id"]
    )
    unique_dependent = unique_payload["direct_dependents"][0]
    assert unique_payload["selected_symbol_ambiguous"] is False
    assert unique_payload["selected_symbol_duplicate_count"] == 1
    assert unique_dependent["symbol_match"] is True
    assert unique_dependent["symbol_match_ambiguous"] is False
    assert unique_dependent["relationship"] == "direct_symbol_name_import"
    assert any("+15" in factor for factor in unique_dependent["score_factors"])


def test_score_cap_is_explained() -> None:
    capped, capped_factors = _score(
        depth=1,
        import_count=5,
        imported_names=["a", "b", "c"],
        verified=True,
        is_test=True,
        symbol_match=True,
        symbol_ambiguous=False,
        dependent_files=10,
    )
    assert capped == 100
    assert any("Score cap applied" in factor for factor in capped_factors)
    assert any("→ 100" in factor for factor in capped_factors)

    uncapped, uncapped_factors = _score(
        depth=3,
        import_count=0,
        imported_names=[],
        verified=False,
        is_test=False,
        symbol_match=False,
        symbol_ambiguous=False,
        dependent_files=0,
    )
    assert uncapped == 40
    assert not any("Score cap applied" in factor for factor in uncapped_factors)


def test_multiple_paths_and_edge_roles(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "diamond-impact"
    write(root, "seed.py", "def seed():\n    return 1\n")
    write(root, "a.py", "from seed import seed\n")
    write(root, "b.py", "from seed import seed\n")
    write(root, "c.py", "from a import seed\nfrom b import seed\n")
    repo = import_and_scan(client, root)

    payload = impact(client, repo["id"], "seed.py")

    assert paths(payload["direct_dependents"]) == ["a.py", "b.py"]
    assert paths(payload["indirect_dependents"]) == ["c.py"]
    assert payload["indirect_dependents"][0]["dependency_chain"] == [
        "seed.py",
        "a.py",
        "c.py",
    ]
    assert len(payload["nodes"]) == 4
    assert len({item["path"] for item in payload["nodes"]}) == 4

    roles = {
        (edge["source_path"], edge["target_path"]): edge["impact_role"]
        for edge in payload["edges"]
    }
    assert roles[("a.py", "seed.py")] == "propagation"
    assert roles[("b.py", "seed.py")] == "propagation"
    assert roles[("c.py", "a.py")] == "propagation"
    assert roles[("c.py", "b.py")] == "context"
