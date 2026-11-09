"""End-to-end code intelligence through the scanning pipeline and API."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from tests.helpers import import_and_scan, wait_for_scan


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def build_intel_repo(tmp_path: Path) -> Path:
    root = tmp_path / "intel-repo"
    write(root, "app/__init__.py", "")
    write(root, "app/services/__init__.py", "")
    write(
        root,
        "app/services/users.py",
        "class User:\n"
        "    def name(self):\n"
        "        return 'x'\n"
        "\n"
        "def get_user(user_id: int):\n"
        "    return User()\n",
    )
    write(
        root,
        "app/main.py",
        "import json\n"
        "from app.services import users\n"
        "\n"
        "def run():\n"
        "    return users.get_user(1)\n",
    )
    write(
        root,
        "web/tsconfig.json",
        '{"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"]}}}\n',
    )
    write(root, "web/src/thing.ts", "export interface Thing { id: string }\n")
    write(
        root,
        "web/src/utils.ts",
        "export default function helper(n: number) {\n  return n + 1;\n}\n",
    )
    write(
        root,
        "web/src/app.ts",
        'import type { Thing } from "./thing";\n'
        'import helper from "./utils";\n'
        'import missing from "./missing";\n'
        'import React from "react";\n'
        'import { aliasThing } from "@/thing";\n'
        "\n"
        "export function boot(a: number) {\n"
        "  return helper(a);\n"
        "}\n",
    )
    write(root, "web/src/broken.ts", "export class Broken {\n")
    write(root, "README.md", "# Intelligence fixture\n")
    return root


def test_scan_persists_symbols_imports_and_dependencies(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_intel_repo(tmp_path))
    detail = client.get(f"/api/v1/repos/{repo['id']}").json()

    assert detail["status"] == "ready"
    assert detail["supported_file_count"] == 8
    assert detail["symbol_count"] >= 7
    assert detail["import_count"] == 7
    assert detail["dependency_count"] == 3


def test_symbols_endpoint_filters_and_searches(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_intel_repo(tmp_path))

    file_payload = client.get(
        f"/api/v1/repos/{repo['id']}/symbols", params={"path": "web/src/app.ts"}
    ).json()
    assert file_payload["file"]["parse_status"] == "ok"
    assert file_payload["file"]["symbol_count"] == 1
    assert [symbol["name"] for symbol in file_payload["symbols"]] == ["boot"]
    assert file_payload["symbols"][0]["start_line"] == 7
    assert file_payload["symbols"][0]["end_line"] == 9

    search = client.get(
        f"/api/v1/repos/{repo['id']}/symbols", params={"q": "User"}
    ).json()
    names = {symbol["name"] for symbol in search["symbols"]}
    assert "User" in names
    user = next(symbol for symbol in search["symbols"] if symbol["name"] == "User")
    assert user["kind"] == "class"
    assert user["file_path"] == "app/services/users.py"

    classes = client.get(
        f"/api/v1/repos/{repo['id']}/symbols", params={"kind": "class"}
    ).json()
    assert all(symbol["kind"] == "class" for symbol in classes["symbols"])


def test_imports_and_resolution_statuses(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_intel_repo(tmp_path))

    main_imports = client.get(
        f"/api/v1/repos/{repo['id']}/imports", params={"path": "app/main.py"}
    ).json()
    by_module = {item["module"]: item for item in main_imports["imports"]}
    assert by_module["json"]["status"] == "external"
    assert by_module["app.services"]["status"] == "resolved"
    assert by_module["app.services"]["target_path"] == "app/services/users.py"
    assert by_module["app.services"]["imported_name"] == "users"

    web_imports = client.get(
        f"/api/v1/repos/{repo['id']}/imports", params={"path": "web/src/app.ts"}
    ).json()
    rows = {(item["module"], item["imported_name"]): item for item in web_imports["imports"]}

    assert rows[("./thing", "Thing")]["is_type_only"] is True
    assert rows[("./thing", "Thing")]["target_path"] == "web/src/thing.ts"
    assert rows[("./utils", "default")]["status"] == "resolved"
    assert rows[("./missing", "default")]["status"] == "unresolved"
    assert rows[("react", "default")]["status"] == "external"
    assert rows[("@/thing", "aliasThing")]["status"] == "resolved"
    assert rows[("@/thing", "aliasThing")]["resolution"] == "tsconfig_paths"


def test_dependencies_summary(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_intel_repo(tmp_path))

    payload = client.get(
        f"/api/v1/repos/{repo['id']}/dependencies",
        params={"path": "web/src/app.ts", "direction": "both"},
    ).json()

    assert payload["summary"]["total"] == 5
    assert payload["summary"]["resolved"] == 3
    assert payload["summary"]["external"] == 1
    assert payload["summary"]["unresolved"] == 1

    inbound = client.get(
        f"/api/v1/repos/{repo['id']}/dependencies",
        params={"path": "web/src/thing.ts", "direction": "inbound"},
    ).json()
    assert inbound["summary"]["resolved"] == 2
    assert {item["path"] for item in inbound["dependencies"]} == {"web/src/app.ts"}


def test_intelligence_statistics_and_parse_errors(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_intel_repo(tmp_path))
    detail = client.get(f"/api/v1/repos/{repo['id']}").json()

    payload = client.get(f"/api/v1/repos/{repo['id']}/intelligence").json()
    stats = payload["statistics"]

    assert stats["files_supported"] == 8
    assert stats["files_parsed"] == 8
    assert stats["files_failed"] == 0
    assert stats["symbols"] == detail["symbol_count"]
    assert stats["imports"] == 7
    assert stats["by_language"]["python"] >= 4
    assert stats["by_language"]["typescript"] >= 3
    assert payload["run"]["status"] == "completed"
    assert payload["run"]["symbols_extracted"] == detail["symbol_count"]

    errors = {item["path"]: item for item in payload["parse_errors"]}
    assert "web/src/broken.ts" in errors
    assert errors["web/src/broken.ts"]["status"] == "partial"


def test_reindexing_is_idempotent(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_intel_repo(tmp_path))
    first = client.get(f"/api/v1/repos/{repo['id']}").json()

    response = client.post(f"/api/v1/repos/{repo['id']}/index")
    assert response.status_code == 202
    run = wait_for_scan(client, repo["id"])
    assert run["status"] == "completed"

    second = client.get(f"/api/v1/repos/{repo['id']}").json()
    assert second["symbol_count"] == first["symbol_count"]
    assert second["import_count"] == first["import_count"]
    assert second["index_generation"] == first["index_generation"] + 1


def test_unsupported_and_empty_files(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_intel_repo(tmp_path))

    readme = client.get(
        f"/api/v1/repos/{repo['id']}/symbols", params={"path": "README.md"}
    ).json()
    assert readme["symbols"] == []
    assert readme["file"]["parse_status"] == "skipped"

    empty = client.get(
        f"/api/v1/repos/{repo['id']}/symbols", params={"path": "app/__init__.py"}
    ).json()
    assert empty["symbols"] == []
    assert empty["file"]["parse_status"] == "ok"
    assert empty["file"]["symbol_count"] == 0


def test_repository_deletion_removes_intelligence(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_intel_repo(tmp_path))

    assert client.delete(f"/api/v1/repos/{repo['id']}").status_code == 204

    with closing(sqlite3.connect(settings.database_path)) as connection:
        for table in ("symbols", "edges"):
            count = connection.execute(
                f"SELECT COUNT(*) FROM {table} WHERE repo_id = ?", (repo["id"],)
            ).fetchone()[0]
            assert count == 0, table


def test_intelligence_endpoint_validation(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_intel_repo(tmp_path))
    repo_id = repo["id"]

    assert client.get("/api/v1/repos/9999/symbols").status_code == 404
    assert client.get(f"/api/v1/repos/{repo_id}/imports").status_code == 422
    assert (
        client.get(
            f"/api/v1/repos/{repo_id}/dependencies",
            params={"path": "web/src/app.ts", "direction": "sideways"},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/repos/{repo_id}/symbols", params={"path": "../secret.py"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            f"/api/v1/repos/{repo_id}/imports", params={"path": ".env"}
        ).status_code
        == 404
    )


def test_a_broken_file_does_not_abort_the_run(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("simulated persistence failure")

    monkeypatch.setattr("app.indexer.intelligence._insert_symbols", boom)

    repo = import_and_scan(client, build_intel_repo(tmp_path))
    run = client.get(f"/api/v1/repos/{repo['id']}/intelligence").json()["run"]

    assert run["status"] == "completed"
    assert run["files_parse_failed"] >= 1
    assert client.get(f"/api/v1/repos/{repo['id']}").json()["status"] == "ready"
