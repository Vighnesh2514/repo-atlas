"""Test discovery, static coverage mapping, test impact and change risk."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from tests.helpers import import_and_scan, wait_for_scan
from tests.test_incremental_indexing import rescan


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def git(root: Path, *args: str) -> str:
    executable = shutil.which("git")
    assert executable is not None, "Git is required for these tests"
    completed = subprocess.run(
        [executable, "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def commit_all(root: Path) -> None:
    git(root, "add", ".")
    git(root, "commit", "-m", "fixture")


def build_repo(root: Path, *, git_enabled: bool = False) -> None:
    if git_enabled:
        root.mkdir(parents=True, exist_ok=True)
        git(root, "init", "-b", "main")
        git(root, "config", "user.name", "RepoAtlas Tests")
        git(root, "config", "user.email", "tests@example.invalid")
    write(
        root,
        "lib/calc.py",
        """
def apply_discount(value):
    return value


def calculate_total(value):
    return apply_discount(value)


def unused(value):
    return value
""".lstrip(),
    )
    write(
        root,
        "lib/service.py",
        """
from lib.calc import calculate_total


def process(value):
    return calculate_total(value)
""".lstrip(),
    )
    write(
        root,
        "tests/test_calc.py",
        """
from lib.calc import calculate_total
from lib.calc import apply_discount


def test_total():
    assert calculate_total(2) == 2


def test_discount():
    assert apply_discount(2) == 2
""".lstrip(),
    )
    write(
        root,
        "web/calc.ts",
        """
export function total(value: number): number {
  return value;
}

export function checkout(value: number): number {
  return total(value);
}
""".lstrip(),
    )
    write(
        root,
        "web/__tests__/calc.test.ts",
        """
import { checkout } from "../calc";

describe("checkout", () => {
  it("works", () => {
    expect(checkout(1)).toBe(1);
  });
});
""".lstrip(),
    )
    if git_enabled:
        commit_all(root)


def catalog(client: TestClient, repo_id: int) -> dict:
    response = client.get(f"/api/v1/repos/{repo_id}/tests")
    assert response.status_code == 200, response.text
    return response.json()


def find_test(client: TestClient, repo_id: int, name: str) -> dict:
    body = catalog(client, repo_id)
    matches = [item for item in body["tests"] if item["name"] == name]
    assert matches, body
    return matches[0]


def function_by_name(client: TestClient, repo_id: int, name: str) -> dict:
    body = client.get(
        f"/api/v1/repos/{repo_id}/functions", params={"q": name}
    ).json()
    matches = [item for item in body["functions"] if item["name"] == name]
    assert matches, body
    return matches[0]


def test_python_and_typescript_discovery_and_mapping(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "test-impact"
    build_repo(root)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])

    body = catalog(client, repo_id)
    names = {item["name"] for item in body["tests"]}
    assert {"test_total", "test_discount", "works"} <= names
    js = next(item for item in body["tests"] if item["name"] == "works")
    assert js["framework"] == "javascript"
    assert js["direct_function_count"] == 1

    total_test = find_test(client, repo_id, "test_total")
    detail = client.get(
        f"/api/v1/repos/{repo_id}/tests/{total_test['id']}"
    ).json()
    chain = {
        item["qualname"]: (item["depth"], item["direct"])
        for item in detail["functions"]
    }
    assert chain["calculate_total"] == (1, True)
    assert chain["apply_discount"] == (2, False)
    assert detail["functions"][0]["is_test_file"] is False

    js_detail = client.get(
        f"/api/v1/repos/{repo_id}/tests/{js['id']}"
    ).json()
    js_chain = {
        item["qualname"]: (item["depth"], item["direct"])
        for item in js_detail["functions"]
    }
    assert js_chain["checkout"] == (1, True)
    assert js_chain["total"] == (2, False)

    total = function_by_name(client, repo_id, "total")
    tests = client.get(
        f"/api/v1/repos/{repo_id}/functions/{total['id']}/tests"
    ).json()
    assert [item["name"] for item in tests["tests"]] == ["works"]
    assert tests["risk"]["covered"] is True


def test_uncovered_function_multi_impact_and_dedup(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "multi-impact"
    build_repo(root)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    calc = function_by_name(client, repo_id, "calculate_total")
    discount = function_by_name(client, repo_id, "apply_discount")
    unused = function_by_name(client, repo_id, "unused")

    unused_tests = client.get(
        f"/api/v1/repos/{repo_id}/functions/{unused['id']}/tests"
    ).json()
    assert unused_tests["tests"] == []
    assert unused_tests["risk"]["covered"] is False

    impact = client.post(
        f"/api/v1/repos/{repo_id}/tests/impact",
        json={"function_ids": [calc["id"], discount["id"], unused["id"]]},
    )
    assert impact.status_code == 200, impact.text
    body = impact.json()
    assert [item["name"] for item in body["tests"]] == ["test_total", "test_discount"]
    assert [item["name"] for item in body["uncovered_functions"]] == ["unused"]
    assert body["summary"]["function_count"] == 3
    assert body["summary"]["uncovered_function_count"] == 1
    assert body["summary"]["overall_risk"] in {"LOW", "MEDIUM", "HIGH"}
    assert set(body["tests"][0]["affected_by"]) == {"calculate_total", "apply_discount"}


def test_api_validation_generation_and_repository_isolation(
    client: TestClient, tmp_path: Path
) -> None:
    first_root = tmp_path / "first-impact"
    build_repo(first_root)
    first = import_and_scan(client, first_root)
    second_root = tmp_path / "second-impact"
    write(second_root, "only.py", "def alone():\n    return 1\n")
    second = import_and_scan(client, second_root)
    first_id = int(first["id"])
    second_id = int(second["id"])

    assert client.get(f"/api/v1/repos/{first_id}/tests/missing").status_code == 404
    assert client.get("/api/v1/repos/999999/tests").status_code == 404
    stale = client.get(
        f"/api/v1/repos/{first_id}/tests",
        params={"generation": 999},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "stale_generation"
    test_id = find_test(client, first_id, "test_total")["id"]
    stale_detail = client.get(
        f"/api/v1/repos/{first_id}/tests/{test_id}", params={"generation": 999}
    )
    assert stale_detail.status_code == 409
    assert stale_detail.json()["error"]["code"] == "stale_generation"

    foreign_function = function_by_name(client, second_id, "alone")
    cross = client.get(
        f"/api/v1/repos/{first_id}/functions/{foreign_function['id']}/tests"
    )
    assert cross.status_code == 404
    assert cross.json()["error"]["code"] == "function_not_found"

    cross_test = client.get(
        f"/api/v1/repos/{second_id}/tests/{test_id}"
    )
    assert cross_test.status_code == 404


def test_incremental_test_addition_and_deletion(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "incremental-tests"
    build_repo(root)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    unused = function_by_name(client, repo_id, "unused")
    assert client.get(
        f"/api/v1/repos/{repo_id}/functions/{unused['id']}/tests"
    ).json()["tests"] == []

    write(
        root,
        "tests/test_unused.py",
        "from lib.calc import unused\n\ndef test_unused():\n    assert unused(3) == 3\n",
    )
    rescan(client, repo_id)
    assert [item["name"] for item in catalog(client, repo_id)["tests"] if item["name"] == "test_unused"]
    covered = client.get(
        f"/api/v1/repos/{repo_id}/functions/{unused['id']}/tests"
    ).json()
    assert [item["name"] for item in covered["tests"]] == ["test_unused"]
    assert covered["risk"]["covered"] is True

    (root / "tests" / "test_unused.py").unlink()
    rescan(client, repo_id)
    assert not [item for item in catalog(client, repo_id)["tests"] if item["name"] == "test_unused"]


def test_git_change_maps_changed_functions_tests_and_uncovered(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "git-test-impact"
    build_repo(root, git_enabled=True)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])

    write(
        root,
        "lib/calc.py",
        """
def apply_discount(value):
    return value


def calculate_total(value):
    return apply_discount(value) + 1


def new_unused(value):
    return value
""".lstrip(),
    )
    # Function-level test impact needs the changed functions in the current
    # index; the normal developer flow is edit -> re-index -> analyze.
    rescan(client, repo_id)
    response = client.get(f"/api/v1/repos/{repo_id}/tests/git-impact")
    assert response.status_code == 200, response.text
    body = response.json()
    changed = {item["qualname"]: item for item in body["changed_functions"]}
    assert "calculate_total" in changed
    assert "new_unused" in changed
    assert changed["calculate_total"]["symbol_id"] is not None
    assert "test_total" in [item["name"] for item in body["tests"]]
    assert "new_unused" in [item["name"] for item in body["uncovered_functions"]]
    assert body["summary"]["overall_risk"] in {"LOW", "MEDIUM", "HIGH", "INSUFFICIENT_EVIDENCE"}
    assert body["freshness"]["state"] in {"current", "partially_current"}

    # Deleted functions cannot be mapped through current call edges and are
    # reported explicitly instead of invented.
    write(
        root,
        "lib/calc.py",
        """
def calculate_total(value):
    return value
""".lstrip(),
    )
    deleted = client.get(f"/api/v1/repos/{repo_id}/tests/git-impact").json()
    deleted_entry = next(
        item for item in deleted["changed_functions"] if item["name"] == "apply_discount"
    )
    assert deleted_entry["change"] == "deleted"
    assert deleted_entry["symbol_id"] is None
    assert deleted_entry["risk"]["level"] == "INSUFFICIENT_EVIDENCE"


def test_risk_thresholds_are_deterministic_and_explained() -> None:
    from app.analysis.test_impact import TestCatalog, risk_payload

    catalog = TestCatalog(
        repo_id=1,
        generation=1,
        tests=[],
        by_id={},
        function_tests={},
        functions={},
        test_files=set(),
        truncated=False,
    )
    high = risk_payload(
        catalog,
        1,
        incoming_callers=10,
        transitive_callers=20,
        unresolved_calls=2,
    )
    medium = risk_payload(
        catalog,
        2,
        incoming_callers=1,
        transitive_callers=2,
        unresolved_calls=2,
    )
    low = risk_payload(
        catalog,
        3,
        incoming_callers=0,
        transitive_callers=0,
        unresolved_calls=0,
    )
    assert high["level"] == "HIGH"
    assert medium["level"] == "MEDIUM"
    assert low["level"] == "LOW"
    assert all(item["explanation"] for item in (high, medium, low))
    assert high["covered"] is False


def test_unresolved_test_call_is_visible_not_mapped(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "unresolved-tests"
    write(
        root,
        "app.py",
        "def target():\n    return 1\n\ndef dynamic(obj):\n    return obj.unknown()\n",
    )
    write(
        root,
        "tests/test_dynamic.py",
        "from app import dynamic\n\ndef test_dynamic():\n    assert dynamic(object()) is None\n",
    )
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    test = find_test(client, repo_id, "test_dynamic")
    assert test["unresolved_calls"] == 0
    detail = client.get(
        f"/api/v1/repos/{repo_id}/tests/{test['id']}"
    ).json()
    assert [item["name"] for item in detail["functions"]] == ["dynamic"]
