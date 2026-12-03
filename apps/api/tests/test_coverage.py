"""Coverage parsing, safe source mapping, freshness and coverage-aware impact."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.analysis.coverage import CoverageError, parse_coverage
from app.core.config import Settings
from app.services.coverage import normalize_report_path
from tests.helpers import import_and_scan, wait_for_scan
from tests.test_incremental_indexing import rescan

FIXTURES = Path(__file__).parent / "fixtures" / "coverage"


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def build_repo(root: Path, *, git_enabled: bool = False) -> None:
    if git_enabled:
        root.mkdir(parents=True, exist_ok=True)
        git(root, "init", "-b", "main")
        git(root, "config", "user.name", "RepoAtlas Tests")
        git(root, "config", "user.email", "tests@example.invalid")
    write(
        root,
        "pkg/calc.py",
        "def apply_discount(value):\n"
        "    return value\n"
        "\n"
        "def calculate_total(value):\n"
        "    return apply_discount(value)\n"
        "\n"
        "def unused(value):\n"
        "    return value\n",
    )
    write(
        root,
        "tests/test_calc.py",
        "from pkg.calc import calculate_total\n\ndef test_total():\n    assert calculate_total(2) == 2\n",
    )
    if git_enabled:
        git(root, "add", ".")
        git(root, "commit", "-m", "fixture")


def git(root: Path, *args: str) -> str:
    executable = shutil.which("git")
    assert executable is not None
    completed = subprocess.run(
        [executable, "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def coverage_xml() -> str:
    return (FIXTURES / "coverage.xml").read_text(encoding="utf-8")


def lcov() -> str:
    return (FIXTURES / "lcov.info").read_text(encoding="utf-8")


def function_by_name(client: TestClient, repo_id: int, name: str) -> dict:
    payload = client.get(
        f"/api/v1/repos/{repo_id}/functions", params={"q": name}
    ).json()
    matches = [item for item in payload["functions"] if item["name"] == name]
    assert matches, payload
    return matches[0]


def import_report(
    client: TestClient,
    repo_id: int,
    *,
    content: str,
    fmt: str = "coverage_xml",
    confirm: bool = True,
) -> dict:
    response = client.post(
        f"/api/v1/repos/{repo_id}/coverage/import",
        json={
            "format": fmt,
            "content": content,
            "confirm": confirm,
            "source_name": "fixture-report",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_xml_and_lcov_parsers_support_lines_and_branches() -> None:
    xml = parse_coverage(coverage_xml(), "auto")
    assert xml.format == "coverage_xml"
    assert {item.path for item in xml.files} == {"pkg/calc.py", "pkg/unmatched.py"}
    calc = next(item for item in xml.files if item.path == "pkg/calc.py")
    assert len(calc.lines) == 6
    assert calc.lines[4].branch_covered == 1
    assert calc.lines[4].branch_total == 2
    assert xml.covered_lines == 4

    lcov_report = parse_coverage(lcov(), "auto")
    assert lcov_report.format == "lcov"
    assert lcov_report.files[0].lines[1].covered is True
    assert lcov_report.files[0].lines[5].covered is False
    assert lcov_report.files[0].branch_covered == 1
    assert lcov_report.files[0].branch_total == 2


def test_malformed_and_unsafe_reports_are_rejected() -> None:
    with pytest.raises(CoverageError):
        parse_coverage("<coverage><broken></coverage>", "coverage_xml")
    with pytest.raises(CoverageError):
        parse_coverage(
            '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY y "z">]><coverage/>',
            "coverage_xml",
        )
    with pytest.raises(CoverageError):
        parse_coverage("not a report", "auto")
    empty = parse_coverage("TN:\nend_of_record\n", "lcov")
    assert empty.files == []


def test_path_normalization_rejects_escape_and_external_absolute_paths(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    indexed = {"pkg/calc.py", "pkg/nested/mod.py"}
    assert normalize_report_path("pkg/calc.py", root, indexed)[0] == "pkg/calc.py"
    assert normalize_report_path("./pkg/calc.py", root, indexed)[0] == "pkg/calc.py"
    assert normalize_report_path("pkg\\calc.py", root, indexed)[0] == "pkg/calc.py"
    assert normalize_report_path("../secret.py", root, indexed)[0] is None
    assert normalize_report_path("/etc/passwd", root, indexed)[0] is None
    absolute = str((root / "pkg" / "calc.py").resolve())
    assert normalize_report_path(absolute, root, indexed)[0] == "pkg/calc.py"
    assert normalize_report_path("C:/outside/secret.py", root, indexed)[0] is None
    external_label = normalize_report_path("/outside/secret.py", root, indexed)[1]
    assert external_label.startswith("<external>/")
    assert "/" not in external_label.removeprefix("<external>/")


def test_api_rejects_traversal_external_paths_and_empty_reports(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "coverage-security"
    build_repo(root)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    xml = (
        '<?xml version="1.0"?><coverage><packages><package><classes>'
        '<class filename="../secret.py"><lines><line number="1" hits="1"/></lines></class>'
        '<class filename="C:/outside/secret.py"><lines><line number="1" hits="1"/></lines></class>'
        '<class filename="pkg/unknown.py"><lines><line number="1" hits="1"/></lines></class>'
        "</classes></package></packages></coverage>"
    )
    preview = client.post(
        f"/api/v1/repos/{repo_id}/coverage/preview",
        json={"format": "coverage_xml", "content": xml},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["summary"]["matched_files"] == 0
    assert body["summary"]["unmatched_files"] == 3
    labels = [item["path"] for item in body["unmatched_files"]]
    assert all(not label.startswith(("/", "C:")) for label in labels)
    assert any(label.startswith("<invalid>/") for label in labels)
    assert any(label.startswith("<external>/") for label in labels)

    empty = client.post(
        f"/api/v1/repos/{repo_id}/coverage/import",
        json={"format": "lcov", "content": "TN:\nend_of_record\n", "confirm": True},
    )
    assert empty.status_code == 400
    assert empty.json()["error"]["code"] == "coverage_report_empty"


def test_import_preview_summary_files_functions_and_multiple_reports(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "coverage-api"
    build_repo(root)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])

    preview = client.post(
        f"/api/v1/repos/{repo_id}/coverage/preview",
        json={"format": "auto", "content": coverage_xml()},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["summary"]["matched_files"] == 1
    assert body["summary"]["unmatched_files"] == 1
    assert body["matched_files"][0]["path"] == "pkg/calc.py"

    unconfirmed = client.post(
        f"/api/v1/repos/{repo_id}/coverage/import",
        json={"format": "coverage_xml", "content": coverage_xml()},
    )
    assert unconfirmed.status_code == 400
    assert unconfirmed.json()["error"]["code"] == "coverage_confirmation_required"

    report = import_report(client, repo_id, content=coverage_xml())
    assert report["matched_files"] == 1
    assert report["unmatched_files"] == 1
    assert report["freshness"]["status"] == "PARTIALLY_MATCHED"
    assert report["format"] == "coverage_xml"

    summary = client.get(f"/api/v1/repos/{repo_id}/coverage/summary").json()
    assert summary["report"]["id"] == report["id"]
    assert summary["report"]["covered_lines"] == 3

    files = client.get(
        f"/api/v1/repos/{repo_id}/coverage/files",
        params={"report_id": report["id"]},
    ).json()
    assert files["total"] == 2
    matched = next(item for item in files["files"] if item["matched"])
    assert matched["path"] == "pkg/calc.py"
    detail = client.get(
        f"/api/v1/repos/{repo_id}/coverage/files/{matched['file_id']}",
        params={"report_id": report["id"]},
    ).json()
    assert len(detail["lines"]) == 6
    statuses = {item["qualname"]: item["status"] for item in detail["functions"]}
    assert statuses["apply_discount"] == "COVERED"
    assert statuses["calculate_total"] == "PARTIALLY_COVERED"
    assert statuses["unused"] == "UNCOVERED"

    calc = function_by_name(client, repo_id, "calculate_total")
    function = client.get(
        f"/api/v1/repos/{repo_id}/coverage/functions/{calc['id']}",
        params={"report_id": report["id"]},
    ).json()
    assert function["coverage_status"] == "PARTIALLY_COVERED"
    assert function["coverage"]["uncovered_lines"] == 1
    assert function["static_tests"][0]["name"] == "test_total"

    second = import_report(client, repo_id, content=lcov(), fmt="lcov")
    reports = client.get(f"/api/v1/repos/{repo_id}/coverage").json()["reports"]
    assert [item["id"] for item in reports[:2]] == [second["id"], report["id"]]
    assert reports[0]["is_active"] is True
    assert reports[1]["is_active"] is False


def test_stale_freshness_generation_guards_and_repository_isolation(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "coverage-stale"
    build_repo(root)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    report = import_report(client, repo_id, content=coverage_xml())

    assert client.get(
        f"/api/v1/repos/{repo_id}/coverage",
        params={"generation": 999},
    ).status_code == 409
    stale_detail = client.get(
        f"/api/v1/repos/{repo_id}/coverage/summary",
        params={"report_id": report["id"], "generation": 999},
    )
    assert stale_detail.status_code == 409

    other_root = tmp_path / "coverage-other"
    write(other_root, "other.py", "def other():\n    return 1\n")
    other = import_and_scan(client, other_root)
    other_id = int(other["id"])
    assert client.get(
        f"/api/v1/repos/{other_id}/coverage/summary",
        params={"report_id": report["id"]},
    ).status_code == 404

    write(root, "pkg/calc.py", "def calculate_total(value):\n    return value\n")
    rescan(client, repo_id)
    stale = client.get(f"/api/v1/repos/{repo_id}/coverage/summary").json()
    assert stale["report"]["freshness"]["status"] == "STALE"


def test_coverage_aware_impact_and_uncovered_risk(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "coverage-impact"
    build_repo(root)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    report = import_report(client, repo_id, content=coverage_xml())
    calc = function_by_name(client, repo_id, "calculate_total")
    unused = function_by_name(client, repo_id, "unused")

    response = client.post(
        f"/api/v1/repos/{repo_id}/coverage/impact",
        json={"function_ids": [calc["id"], unused["id"]], "report_id": report["id"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    by_name = {item["function"]["name"]: item for item in body["functions"]}
    assert by_name["calculate_total"]["coverage"]["status"] == "PARTIALLY_COVERED"
    assert by_name["calculate_total"]["risk"]["coverage_evidence"] == "PARTIAL"
    assert by_name["unused"]["coverage"]["status"] == "UNCOVERED"
    assert by_name["unused"]["risk"]["coverage_evidence"] == "UNCOVERED"
    assert body["summary"]["overall_risk"] in {"MEDIUM", "HIGH"}


def test_coverage_git_impact_requires_indexed_current_functions(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "coverage-git"
    build_repo(root, git_enabled=True)
    repo = import_and_scan(client, root)
    repo_id = int(repo["id"])
    report = import_report(client, repo_id, content=coverage_xml())
    write(root, "pkg/calc.py", "def calculate_total(value):\n    return value + 1\n")
    rescan(client, repo_id)
    response = client.get(
        f"/api/v1/repos/{repo_id}/coverage/git-impact",
        params={"report_id": report["id"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "changed_functions" in body
    assert any(
        item["name"] == "calculate_total" and item["coverage"] is not None
        for item in body["changed_functions"]
    )
    assert body["report"]["freshness"]["status"] in {"STALE", "PARTIALLY_MATCHED"}
