"""Phase 5.1 source search and evidence tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.errors import AppError
from app.services.search import read_source_range
from tests.helpers import import_and_scan, make_directory_link, wait_for_scan

APP_PY = '''"""Invoice service."""


def calculate_total(items):
    return sum(item["price"] for item in items)


def apply_discount(total, percent):
    return total * (1 - percent / 100)
'''

UTIL_PY = """def normalize_name(value):
    return value.strip().lower()
"""

CLIENT_TS = """import { helper } from "./helper";

export function fetchInvoice(id: string) {
  return helper(id);
}
"""

HELPER_TS = """export function helper(id: string) {
  return id;
}
"""


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def build_search_repo(tmp_path: Path, name: str = "search-repo") -> Path:
    root = tmp_path / name

    write(root, "app.py", APP_PY)
    write(root, "lib/util.py", UTIL_PY)

    filler = "\n".join(f"# filler line {index}" for index in range(1, 31))
    write(
        root,
        "lib/big.py",
        f'{filler}\nNEEDLE = "unique_search_token"\n'
        + "\n".join(f"# trailing {index}" for index in range(32, 41))
        + "\n",
    )

    write(root, "web/client.ts", CLIENT_TS)
    write(root, "web/helper.ts", HELPER_TS)
    write(root, "docs/notes.md", "Invoice handling notes.\n")

    long_body = "\n".join(f"    step_{index} = {index}" for index in range(1, 29))
    write(
        root,
        "lib/long.py",
        f"def long_running():\n{long_body}\n    return 1\n",
    )

    # Excluded at scan time: secret names and generated/binary files.
    write(root, ".env", "SECRET_TOKEN=super-secret-value-1234567890\n")
    write(root, "config/private.key", "-----BEGIN RSA PRIVATE KEY-----\n")
    write(root, "bundle.min.js", "var generated = true;\n")
    write(root, "node_modules/pkg/ignored.py", "IGNORED = 1\n")

    binary = root / "assets" / "logo.bin"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00BINARY_NEEDLE")

    # Harmless name, secret-shaped content: stored for metadata, never chunked.
    write(
        root,
        "suspicious.py",
        'TOKEN = "-----BEGIN RSA PRIVATE KEY-----"\n',
    )
    return root


def search(client: TestClient, repo_id: int, **params: object) -> dict:
    response = client.get(f"/api/v1/repos/{repo_id}/search", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def result_paths(payload: dict) -> list[str]:
    return [result["path"] for result in payload["results"]]


def test_filename_search_returns_complete_result_shape(
    client: TestClient, tmp_path: Path
) -> None:
    root = build_search_repo(tmp_path)
    repo = import_and_scan(client, root)

    response = client.get(
        f"/api/v1/repos/{repo['id']}/search",
        params={"q": "app.py", "type": "filename"},
    )
    assert response.status_code == 200
    payload = response.json()

    assert payload["repo_id"] == repo["id"]
    assert payload["generation"] >= 1
    assert payload["type"] == "filename"
    assert payload["total"] == 1
    assert payload["has_more"] is False

    result = payload["results"][0]
    assert result["id"].startswith("file:")
    assert result["repo_id"] == repo["id"]
    assert result["file_id"] > 0
    assert result["path"] == "app.py"
    assert result["name"] == "app.py"
    assert result["language"] == "python"
    assert result["match_type"] == "filename"
    assert result["symbol"] is None
    assert result["line"] == 1
    assert result["score"] > 0
    assert result["ranking"] == "Exact filename match"
    assert result["stale"] is False
    assert "calculate_total" in result["snippet"]

    assert str(tmp_path) not in response.text
    assert "C:\\" not in response.text


def test_path_search(client: TestClient, tmp_path: Path) -> None:
    root = build_search_repo(tmp_path)
    repo = import_and_scan(client, root)

    payload = search(client, repo["id"], q="lib/", type="path")
    assert set(result_paths(payload)) == {"lib/big.py", "lib/long.py", "lib/util.py"}
    assert all(result["match_type"] == "path" for result in payload["results"])


def test_symbol_search_uses_ast_index_and_exact_lines(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))

    payload = search(client, repo["id"], q="calculate_total", type="symbol")
    assert payload["total"] == 1
    result = payload["results"][0]

    assert result["match_type"] == "symbol"
    assert result["path"] == "app.py"
    assert result["symbol"] is not None
    assert result["symbol"]["name"] == "calculate_total"
    assert result["symbol"]["kind"] == "function"
    assert result["start_line"] == 4
    assert result["end_line"] == 5
    assert result["line"] == 4
    snippet_lines = result["snippet"].splitlines()
    assert snippet_lines[0].startswith("def calculate_total")
    assert "return sum" in snippet_lines[1]


def test_long_symbol_keeps_the_exact_span(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))

    payload = search(client, repo["id"], q="long_running", type="symbol")
    assert payload["total"] == 1
    result = payload["results"][0]
    assert result["start_line"] == 1
    assert result["end_line"] == 30
    assert result["snippet"].splitlines()[0].startswith("def long_running")


def test_code_search_returns_accurate_chunk_line_numbers(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))

    payload = search(client, repo["id"], q="unique_search_token", type="code")
    hits = [result for result in payload["results"] if result["path"] == "lib/big.py"]
    assert len(hits) == 1
    hit = hits[0]

    assert hit["match_type"] == "code"
    assert hit["start_line"] == 28
    assert hit["end_line"] == 39
    assert "unique_search_token" in hit["snippet"]
    assert hit["snippet"].splitlines()[3] == 'NEEDLE = "unique_search_token"'
    assert hit["score"] > 0
    assert "BM25" in hit["ranking"]


def test_exact_phrase_search(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))

    payload = search(client, repo["id"], q='"apply_discount"', type="code")
    assert "app.py" in result_paths(payload)

    miss = search(client, repo["id"], q='"discount apply"', type="code")
    assert "app.py" not in result_paths(miss)


def test_case_insensitive_keyword_search(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))

    payload = search(client, repo["id"], q="INVOICE", type="code")
    assert "app.py" in result_paths(payload)

    filename = search(client, repo["id"], q="APP.PY", type="filename")
    assert "app.py" in result_paths(filename)


def test_multiple_keywords_require_all_terms(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))

    both = search(client, repo["id"], q="invoice total", type="code")
    assert "app.py" in result_paths(both)

    impossible = search(client, repo["id"], q="invoice zzzznotthere", type="code")
    assert impossible["results"] == []


def test_empty_and_invalid_queries(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/search"

    assert client.get(base).status_code == 422
    assert client.get(base, params={"q": ""}).status_code == 422
    assert client.get(base, params={"q": "x", "type": "regex"}).status_code == 422
    assert client.get(base, params={"q": "x", "type": "code", "language": "x" * 41}).status_code == 422

    # FTS5 operators must be treated as plain text, never as query syntax.
    assert client.get(base, params={"q": "AND", "type": "code"}).status_code == 200
    assert client.get(base, params={"q": "OR NOT NEAR", "type": "code"}).status_code == 200


def test_pagination_is_stable_and_disjoint(client: TestClient, tmp_path: Path) -> None:
    root = build_search_repo(tmp_path)
    for index in range(4):
        write(root, f"extra/module_{index}.py", f"VALUE_{index} = {index}\n")
    repo = import_and_scan(client, root)

    first = search(
        client, repo["id"], q=".py", type="filename", page=1, page_size=3
    )
    second = search(
        client, repo["id"], q=".py", type="filename", page=2, page_size=3
    )

    assert first["total"] == second["total"]
    assert len(first["results"]) == 3
    assert first["has_more"] is True
    assert {item["id"] for item in first["results"]}.isdisjoint(
        {item["id"] for item in second["results"]}
    )

    beyond = search(
        client, repo["id"], q=".py", type="filename", page=99, page_size=3
    )
    assert beyond["results"] == []


def test_result_limits_are_enforced(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/search"

    assert client.get(base, params={"q": "x", "page_size": 0}).status_code == 422
    assert client.get(base, params={"q": "x", "page_size": 51}).status_code == 422
    assert client.get(base, params={"q": "x", "page": 0}).status_code == 422

    payload = search(client, repo["id"], q=".py", type="filename", page_size=50)
    assert payload["page_size"] == 50


def test_all_mode_reports_limits(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import search as search_service

    repo = import_and_scan(client, build_search_repo(tmp_path))
    monkeypatch.setattr(search_service, "ALL_FETCH_PER_TYPE", 1)
    monkeypatch.setattr(search_service, "MAX_ALL_RESULTS", 2)

    payload = search(client, repo["id"], q="py", type="all")
    assert payload["limited"] is True
    assert payload["total_is_exact"] is False
    assert len(payload["results"]) <= 2


def test_language_and_directory_filters(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))

    python_only = search(client, repo["id"], q="def", type="code", language="python")
    assert python_only["results"]
    assert all(result["language"] == "python" for result in python_only["results"])

    typescript_only = search(
        client, repo["id"], q="helper", type="code", language="typescript"
    )
    assert typescript_only["results"]
    assert all(result["language"] == "typescript" for result in typescript_only["results"])

    web = search(client, repo["id"], q=".ts", type="filename", directory="web")
    assert set(result_paths(web)) == {"web/client.ts", "web/helper.ts"}

    web_code = search(client, repo["id"], q="helper", type="code", directory="web")
    assert {result["path"] for result in web_code["results"]} == {
        "web/client.ts",
        "web/helper.ts",
    }

    root_only = search(client, repo["id"], q=".py", type="filename", directory=".")
    assert "app.py" in result_paths(root_only)
    assert "lib/util.py" not in result_paths(root_only)


def test_secret_and_binary_content_is_never_indexed(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))

    assert search(client, repo["id"], q="SECRET_TOKEN", type="code")["results"] == []
    assert search(client, repo["id"], q="PRIVATE", type="code")["results"] == []
    assert search(client, repo["id"], q="IGNORED", type="code")["results"] == []
    assert search(client, repo["id"], q="BINARY_NEEDLE", type="code")["results"] == []
    assert search(client, repo["id"], q=".env", type="filename")["results"] == []
    assert search(client, repo["id"], q="private.key", type="filename")["results"] == []

    skipped = search(client, repo["id"], q="suspicious.py", type="filename")
    assert result_paths(skipped) == ["suspicious.py"]

    assert client.get(
        f"/api/v1/repos/{repo['id']}/evidence",
        params={"path": ".env", "start_line": 1},
    ).status_code == 404

    # Secret-shaped content that was stored under a harmless name is refused.
    evidence = client.get(
        f"/api/v1/repos/{repo['id']}/evidence",
        params={"path": "suspicious.py", "start_line": 1},
    )
    assert evidence.status_code == 403
    assert evidence.json()["error"]["code"] == "sensitive_file"


def test_deleted_file_is_stale_and_evidence_is_404(
    client: TestClient, tmp_path: Path
) -> None:
    root = build_search_repo(tmp_path)
    repo = import_and_scan(client, root)

    (root / "lib" / "util.py").unlink()

    payload = search(client, repo["id"], q="util.py", type="filename")
    assert payload["total"] == 1
    assert payload["results"][0]["stale"] is True
    assert payload["results"][0]["snippet"] == ""

    evidence = client.get(
        f"/api/v1/repos/{repo['id']}/evidence",
        params={"path": "lib/util.py", "start_line": 1},
    )
    assert evidence.status_code == 404
    assert evidence.json()["error"]["code"] == "file_not_found"


def test_modified_file_is_stale_and_evidence_returns_current_text(
    client: TestClient, tmp_path: Path
) -> None:
    root = build_search_repo(tmp_path)
    repo = import_and_scan(client, root)

    write(root, "app.py", APP_PY + "\n# appended after indexing\n")

    payload = search(client, repo["id"], q="app.py", type="filename")
    assert payload["results"][0]["stale"] is True

    evidence = client.get(
        f"/api/v1/repos/{repo['id']}/evidence",
        params={"path": "app.py", "start_line": 1, "end_line": 2},
    )
    assert evidence.status_code == 200
    body = evidence.json()
    assert body["stale"] is True
    assert body["lines"][0] == {"number": 1, "text": '"""Invoice service."""'}
    assert body["current_size_bytes"] > 0


def test_evidence_ranges_are_exact(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}/evidence"

    body = client.get(
        base, params={"path": "app.py", "start_line": 4, "end_line": 5}
    ).json()
    assert body["start_line"] == 4
    assert body["end_line"] == 5
    assert body["line_count"] == 9
    assert body["lines"] == [
        {"number": 4, "text": "def calculate_total(items):"},
        {"number": 5, "text": '    return sum(item["price"] for item in items)'},
    ]
    assert body["content"] == (
        'def calculate_total(items):\n'
        '    return sum(item["price"] for item in items)'
    )
    assert body["stale"] is False
    assert str(tmp_path) not in str(body)

    truncated = client.get(
        base, params={"path": "app.py", "start_line": 8, "end_line": 40}
    ).json()
    assert truncated["end_line"] == 9
    assert truncated["truncated"] is True

    assert client.get(base, params={"path": "app.py", "start_line": 0}).status_code == 422
    assert client.get(base, params={"path": "app.py", "start_line": 5, "end_line": 4}).status_code == 400
    assert client.get(base, params={"path": "app.py", "start_line": 1, "end_line": 501}).status_code == 400
    assert client.get(base, params={"path": "app.py", "start_line": 999}).status_code == 400
    assert client.get(base, params={"path": "nope.py", "start_line": 1}).status_code == 404


def test_path_traversal_is_rejected(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))
    base = f"/api/v1/repos/{repo['id']}"

    assert client.get(base + "/search", params={"q": "x", "directory": "../outside"}).status_code == 400
    assert client.get(base + "/search", params={"q": "x", "directory": "C:/Windows"}).status_code == 400
    assert client.get(base + "/evidence", params={"path": "../outside.py"}).status_code == 400
    assert client.get(base + "/evidence", params={"path": "..\\outside.py"}).status_code == 400
    assert client.get(base + "/evidence", params={"path": "C:\\Windows\\win.ini"}).status_code == 400


def test_symlink_escape_is_rejected(
    client: TestClient, tmp_path: Path, settings
) -> None:
    root = build_search_repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "escaped.py").write_text("ESCAPED = 1\n", encoding="utf-8")
    make_directory_link(root / "linked", outside)

    import_and_scan(client, root)

    with pytest.raises(AppError) as caught:
        read_source_range(root, "linked/escaped.py", settings, 1, 2)
    assert caught.value.code in {"path_outside_repository", "file_not_found"}


def test_cross_repository_isolation(client: TestClient, tmp_path: Path) -> None:
    repo_a = import_and_scan(client, build_search_repo(tmp_path, "repo-a"))
    repo_b = import_and_scan(client, build_search_repo(tmp_path, "repo-b"))

    write(tmp_path / "repo-b", "alpha_only.py", "ALPHA_MARKER = 1\n")
    assert client.post(f"/api/v1/repos/{repo_b['id']}/scan").status_code == 202
    wait_for_scan(client, repo_b["id"])

    in_b = search(client, repo_b["id"], q="ALPHA_MARKER", type="code")
    assert result_paths(in_b) == ["alpha_only.py"]

    in_a = search(client, repo_a["id"], q="ALPHA_MARKER", type="code")
    assert in_a["results"] == []

    # A path that belongs to repository B is invisible from repository A.
    assert (
        client.get(
            f"/api/v1/repos/{repo_a['id']}/evidence",
            params={"path": "alpha_only.py", "start_line": 1},
        ).status_code
        == 404
    )


def test_result_ids_are_stable(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_search_repo(tmp_path))

    first = search(client, repo["id"], q="helper", type="all")
    second = search(client, repo["id"], q="helper", type="all")
    assert [item["id"] for item in first["results"]] == [
        item["id"] for item in second["results"]
    ]
    assert first["generation"] == second["generation"]


def test_repeated_scans_do_not_duplicate_results(client: TestClient, tmp_path: Path) -> None:
    root = build_search_repo(tmp_path)
    repo = import_and_scan(client, root)
    first = search(client, repo["id"], q="unique_search_token", type="code")
    assert len(first["results"]) == 1

    for _ in range(2):
        assert client.post(f"/api/v1/repos/{repo['id']}/scan").status_code == 202
        wait_for_scan(client, repo["id"])

    again = search(client, repo["id"], q="unique_search_token", type="code")
    assert len(again["results"]) == 1
    assert again["total"] == 1


def test_empty_repository(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    repo = import_and_scan(client, root)

    payload = search(client, repo["id"], q="anything", type="all")
    assert payload["total"] == 0
    assert payload["results"] == []
    assert payload["has_more"] is False


def test_unknown_repository_and_invalid_evidence_params(client: TestClient) -> None:
    assert client.get("/api/v1/repos/9999/search", params={"q": "x"}).status_code == 404
    assert (
        client.get("/api/v1/repos/9999/evidence", params={"path": "a.py"}).status_code
        == 404
    )
