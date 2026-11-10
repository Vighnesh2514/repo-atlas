"""Phase 5.2 context building, evidence and freshness tests."""

from __future__ import annotations

import os
import sqlite3
import socket
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.indexer.chunks import hash_source
from app.services.context import _deduplicate, build_context
from app.services.evidence import EvidenceCandidate, SourceSnapshotCache, validate_candidate
from app.services.search import SearchHit
from tests.helpers import import_and_scan, wait_for_scan

APP_PY = '''"""Invoice service."""


def calculate_total(items):
    return sum(item["price"] for item in items)


def calculate_total_v2(items, tax):
    return calculate_total(items) * (1 + tax)
'''

WIDGETS_PY = """class Widget:
    def widget(self):
        return 1
"""

FRESH_PY = 'FLAG = "AAAAA"\n'
NOTES_PY = "MARKER = 1\n"


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def build_context_repo(tmp_path: Path, name: str = "context-repo") -> Path:
    root = tmp_path / name
    write(root, "app.py", APP_PY)
    write(root, "widgets.py", WIDGETS_PY)
    write(root, "fresh.py", FRESH_PY)
    write(root, "notes.py", NOTES_PY)

    lines = [f"# filler {index}" for index in range(1, 31)]
    lines[9] = 'NEEDLE = "needle_token"'
    lines[14] = 'OTHER = "needle_token"'
    lines.insert(0, "def long_running():")
    write(root, "long.py", "\n".join(lines) + "\n")

    write(root, "web/client.ts", 'export function helper() { return 1; }\n')
    write(root, ".env", "SECRET_TOKEN=super-secret-value-1234567890\n")
    write(root, "config/private.key", "-----BEGIN RSA PRIVATE KEY-----\n")
    return root


def post_context(client: TestClient, repo_id: int, **payload: object) -> dict:
    body = {"question": "calculate_total", **payload}
    response = client.post(f"/api/v1/repos/{repo_id}/context", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def connect(settings: Settings) -> sqlite3.Connection:
    connection = sqlite3.connect(settings.database_path)
    connection.row_factory = sqlite3.Row
    return connection


def evidence_by_path(payload: dict, path: str) -> list[dict]:
    return [
        item for item in payload["selected_evidence"] if item["path"] == path
    ]


def test_context_constructs_validated_symbol_evidence(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    response = client.post(
        f"/api/v1/repos/{repo['id']}/context",
        json={"question": "calculate_total", "search_type": "symbol"},
    )
    assert response.status_code == 200
    payload = response.json()

    assert payload["repo_id"] == repo["id"]
    assert payload["generation"] >= 1
    assert payload["completeness"] in {"complete", "partial"}
    assert payload["evidence_count"] == len(payload["selected_evidence"])
    assert payload["character_count"] == sum(
        item["character_count"] for item in payload["selected_evidence"]
    )
    assert payload["estimated_tokens"] == sum(
        item["estimated_tokens"] for item in payload["selected_evidence"]
    )

    item = next(
        entry
        for entry in payload["selected_evidence"]
        if entry["evidence_type"] == "function"
    )
    assert item["path"] == "app.py"
    assert item["symbol_name"] == "calculate_total"
    assert item["start_line"] == 4
    assert item["end_line"] == 5
    assert item["snippet"].startswith("def calculate_total")
    assert item["validation"]["status"] == "valid"
    assert item["freshness"]["status"] == "valid"
    assert item["content_hash"] and len(item["content_hash"]) == 64
    assert item["index_generation"] == payload["generation"]
    assert item["character_count"] == len(item["snippet"])
    assert item["estimated_tokens"] == (len(item["snippet"]) + 3) // 4
    assert item["ranking"]["reason"]
    assert item["ranking"]["components"]["base_score"] > 0
    assert str(tmp_path) not in response.text


def test_ranking_is_deterministic_and_exact_symbol_first(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))

    first = post_context(client, repo["id"], search_type="symbol")
    second = post_context(client, repo["id"], search_type="symbol")

    assert [item["id"] for item in first["selected_evidence"]] == [
        item["id"] for item in second["selected_evidence"]
    ]
    assert [item["ranking"]["score"] for item in first["selected_evidence"]] == [
        item["ranking"]["score"] for item in second["selected_evidence"]
    ]
    assert first["selected_evidence"][0]["symbol_name"] == "calculate_total"


def test_filename_evidence_is_file_metadata(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    payload = post_context(client, repo["id"], question="app.py", search_type="filename")

    assert payload["selected_evidence"]
    item = payload["selected_evidence"][0]
    assert item["path"] == "app.py"
    assert item["evidence_type"] == "file_metadata"
    assert item["retrieval_method"] == "filename"
    assert item["symbol_name"] is None
    assert item["validation"]["status"] == "valid"


def test_overlapping_chunks_merge_without_duplicate_ranges(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    payload = post_context(client, repo["id"], question="needle", search_type="code")

    chunks = [
        item
        for item in payload["selected_evidence"]
        if item["evidence_type"] == "code_chunk"
    ]
    assert len(chunks) == 1
    assert chunks[0]["path"] == "long.py"
    assert chunks[0]["merged_chunks"] >= 2
    assert chunks[0]["start_line"] == 1
    assert chunks[0]["end_line"] >= 21
    assert "needle_token" in chunks[0]["snippet"]
    assert any(
        item["exclusion_reason"].startswith("merged")
        for item in payload["excluded_evidence"]
    )

    ranges = sorted(
        (item["start_line"], item["end_line"])
        for item in payload["selected_evidence"]
        if item["evidence_type"] == "code_chunk"
    )
    for previous, current in zip(ranges, ranges[1:]):
        assert current[0] > previous[1]


def test_multi_term_questions_expand_recall(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    payload = post_context(
        client, repo["id"], question="how is the calculate widget", search_type="all"
    )

    assert payload["search"]["expanded_terms"] == ["calculate", "widget"]
    assert payload["search"]["subquery_count"] >= 2
    paths = {item["path"] for item in payload["selected_evidence"]}
    assert "app.py" in paths
    assert "widgets.py" in paths
    assert payload["completeness"] in {"complete", "partial"}


def test_identical_snippets_are_deduplicated() -> None:
    def candidate(chunk_id: int, start: int, end: int) -> EvidenceCandidate:
        return EvidenceCandidate(
            hit=SearchHit(
                match_type="code",
                result_id=f"chunk:{chunk_id}",
                file_id=1,
                rel_path="same.py",
                name="same.py",
                language="python",
                size_bytes=100,
                mtime_ns=0,
                start_line=start,
                end_line=end,
                score=0.8,
                ranking="test",
                chunk_text="same text",
                chunk_id=chunk_id,
            ),
            evidence_type="code_chunk",
            base_score=0.8,
            type_priority=0.78,
            coverage=1.0,
            matched_terms=("same",),
            total_terms=1,
            exact_bonus=0.0,
            dependency_bonus=0.0,
            score=0.8,
            ranking_reason="test",
            start_line=start,
            end_line=end,
        )

    kept, dropped = _deduplicate(
        [candidate(1, 1, 12), candidate(2, 40, 51)], max_lines_per_item=80
    )
    assert len(kept) == 1
    assert kept[0].hit.chunk_id == 1
    assert any(drop.reason == "duplicate_snippet" for drop in dropped)


def test_distinct_symbols_are_preserved_when_ranges_overlap(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    payload = post_context(client, repo["id"], question="widget", search_type="symbol")

    widget_items = evidence_by_path(payload, "widgets.py")
    names = {item["symbol_name"] for item in widget_items}
    types = {item["evidence_type"] for item in widget_items}
    assert {"Widget", "widget"} <= names
    assert {"class", "method"} <= types
    assert len(widget_items) == 2


def test_item_budget_is_explicit(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    payload = post_context(
        client,
        repo["id"],
        question="def",
        search_type="code",
        context_budget={
            "max_items": 1,
            "max_characters": 24_000,
            "max_estimated_tokens": 6_000,
            "max_lines_per_item": 80,
        },
    )

    assert payload["evidence_count"] == 1
    assert payload["completeness"] == "partial"
    assert any(
        item["exclusion_reason"] == "item_budget"
        for item in payload["excluded_evidence"]
    )


def test_character_budget_truncates_or_excludes_explicitly(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    payload = post_context(
        client,
        repo["id"],
        question="def",
        search_type="code",
        context_budget={
            "max_items": 5,
            "max_characters": 120,
            "max_estimated_tokens": 6_000,
            "max_lines_per_item": 80,
        },
    )

    assert payload["character_count"] <= 120
    assert payload["selected_evidence"]
    first = payload["selected_evidence"][0]
    assert first["character_count"] <= 120
    if first["character_count"] >= 120:
        assert first["truncated"] is True
        assert first["truncation_reason"] in {"character_budget", "token_budget"}


def test_token_budget_and_line_limit(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    payload = post_context(
        client,
        repo["id"],
        question="filler",
        search_type="code",
        context_budget={
            "max_items": 5,
            "max_characters": 24_000,
            "max_estimated_tokens": 100,
            "max_lines_per_item": 4,
        },
    )

    assert payload["estimated_tokens"] <= 100
    for item in payload["selected_evidence"]:
        assert item["estimated_tokens"] == (len(item["snippet"]) + 3) // 4
        assert item["end_line"] - item["start_line"] + 1 <= 4
        if item["truncated"]:
            assert item["truncation_reason"] in {
                "line_limit",
                "token_budget",
                "character_budget",
                "end_of_file",
            }


def test_same_size_same_mtime_change_is_detected_as_stale(
    client: TestClient, tmp_path: Path
) -> None:
    root = build_context_repo(tmp_path)
    repo = import_and_scan(client, root)
    path = root / "fresh.py"
    stat = path.stat()

    path.write_text('FLAG = "BBBBB"\n', encoding="utf-8", newline="\n")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert path.stat().st_size == stat.st_size
    assert path.stat().st_mtime_ns == stat.st_mtime_ns

    payload = post_context(client, repo["id"], question="FLAG", search_type="code")

    assert payload["selected_evidence"] == []
    assert payload["completeness"] == "insufficient"
    stale = [
        item
        for item in payload["excluded_evidence"]
        if item["path"] == "fresh.py"
    ]
    assert stale
    assert stale[0]["validation"]["status"] == "stale"
    assert stale[0]["validation"]["reason"] == "content_hash_mismatch"
    assert payload["validation_summary"]["stale"] >= 1
    assert any("Stale evidence" in warning for warning in payload["warnings"])


def test_deleted_file_is_reported_missing(client: TestClient, tmp_path: Path) -> None:
    root = build_context_repo(tmp_path)
    repo = import_and_scan(client, root)
    (root / "fresh.py").unlink()

    payload = post_context(client, repo["id"], question="FLAG", search_type="code")

    assert payload["selected_evidence"] == []
    missing = [
        item
        for item in payload["excluded_evidence"]
        if item["path"] == "fresh.py"
    ]
    assert missing
    assert missing[0]["validation"]["status"] == "missing"
    assert payload["validation_summary"]["missing"] >= 1
    assert any("no longer exist" in warning for warning in payload["warnings"])


def test_inaccessible_file_is_rejected(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = build_context_repo(tmp_path)
    repo = import_and_scan(client, root)

    original_open = Path.open

    def blocked(self: Path, mode: str = "r", *args, **kwargs):
        if self.name == "app.py" and "b" in mode:
            raise PermissionError("blocked for test")
        return original_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", blocked)

    payload = post_context(
        client, repo["id"], question="calculate_total", search_type="symbol"
    )

    assert payload["selected_evidence"] == []
    blocked_items = [
        item
        for item in payload["excluded_evidence"]
        if item["path"] == "app.py"
    ]
    assert blocked_items
    assert blocked_items[0]["validation"]["status"] == "inaccessible"
    assert payload["validation_summary"]["inaccessible"] >= 1


def test_secret_appearing_after_indexing_is_rejected(
    client: TestClient, tmp_path: Path
) -> None:
    root = build_context_repo(tmp_path)
    repo = import_and_scan(client, root)
    write(root, "notes.py", 'MARKER = "-----BEGIN RSA PRIVATE KEY-----"\n')

    payload = post_context(client, repo["id"], question="MARKER", search_type="code")

    assert payload["selected_evidence"] == []
    secret_items = [
        item
        for item in payload["excluded_evidence"]
        if item["path"] == "notes.py"
    ]
    assert secret_items
    assert secret_items[0]["validation"]["status"] == "rejected_secret"
    assert payload["validation_summary"]["rejected_secret"] >= 1
    assert any("credential pattern" in warning for warning in payload["warnings"])


def test_invalid_range_is_rejected(
    client: TestClient, tmp_path: Path, settings: Settings
) -> None:
    root = build_context_repo(tmp_path)
    repo = import_and_scan(client, root)
    cache = SourceSnapshotCache(root.resolve(), settings)
    candidate = EvidenceCandidate(
        hit=SearchHit(
            match_type="symbol",
            result_id="symbol:test",
            file_id=1,
            rel_path="app.py",
            name="app.py",
            language="python",
            size_bytes=1,
            mtime_ns=0,
            start_line=9999,
            end_line=9999,
            score=0.9,
            ranking="test",
            symbol_id=1,
            symbol_name="calculate_total",
            symbol_kind="function",
            content_hash=hash_source((root / "app.py").read_bytes()),
        ),
        evidence_type="function",
        base_score=0.9,
        type_priority=1.0,
        coverage=1.0,
        matched_terms=("calculate_total",),
        total_terms=1,
        exact_bonus=0.08,
        dependency_bonus=0.0,
        score=1.0,
        ranking_reason="test",
        start_line=9999,
        end_line=9999,
    )
    outcome = validate_candidate(
        candidate,
        cache=cache,
        expected_generation=None,
        current_generation=1,
        max_lines_per_item=80,
    )

    assert outcome.status == "invalid_range"
    assert outcome.reason == "range_past_end_of_file"


def test_index_generation_mismatch_is_stale(
    client: TestClient, tmp_path: Path
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    generation = client.get(f"/api/v1/repos/{repo['id']}").json()["index_generation"]
    payload = post_context(
        client,
        repo["id"],
        question="calculate_total",
        search_type="symbol",
        expected_generation=max(0, generation - 1),
    )
    assert payload["selected_evidence"] == []
    assert payload["completeness"] == "insufficient"
    assert payload["validation_summary"]["stale"] >= 1
    assert any(
        item["validation"]["reason"] == "index_generation_mismatch"
        for item in payload["excluded_evidence"]
    )


def test_cross_repository_isolation(client: TestClient, tmp_path: Path) -> None:
    repo_a = import_and_scan(client, build_context_repo(tmp_path, "repo-a"))
    repo_b = import_and_scan(client, build_context_repo(tmp_path, "repo-b"))

    payload_a = post_context(
        client, repo_a["id"], question="ALPHAMARKERXYZ", search_type="code"
    )
    assert payload_a["selected_evidence"] == []
    assert payload_a["completeness"] == "empty"

    write(tmp_path / "repo-b", "alpha.py", "ALPHAMARKERXYZ = 1\n")
    assert client.post(f"/api/v1/repos/{repo_b['id']}/scan").status_code == 202
    wait_for_scan(client, repo_b["id"])

    payload_b = post_context(
        client, repo_b["id"], question="ALPHAMARKERXYZ", search_type="code"
    )
    assert [item["path"] for item in payload_b["selected_evidence"]] == ["alpha.py"]


def test_empty_and_whitespace_questions(client: TestClient, tmp_path: Path) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))

    empty = post_context(client, repo["id"], question="zzzznotthere")
    assert empty["selected_evidence"] == []
    assert empty["completeness"] == "empty"
    assert empty["warnings"]

    whitespace = client.post(
        f"/api/v1/repos/{repo['id']}/context", json={"question": "   "}
    )
    assert whitespace.status_code == 400

    punctuation = post_context(client, repo["id"], question="???")
    assert punctuation["completeness"] == "empty"


def test_missing_index_hash_requires_rescan(
    client: TestClient, tmp_path: Path, settings: Settings
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))
    connection = connect(settings)
    connection.execute(
        "UPDATE files SET content_hash = NULL WHERE repo_id = ? AND rel_path = 'fresh.py'",
        (repo["id"],),
    )
    connection.commit()
    connection.close()

    payload = post_context(client, repo["id"], question="FLAG", search_type="code")
    assert payload["selected_evidence"] == []
    item = next(
        entry
        for entry in payload["excluded_evidence"]
        if entry["path"] == "fresh.py"
    )
    assert item["validation"]["status"] == "stale"
    assert item["validation"]["reason"] == "missing_indexed_content_hash"


def test_provider_independent_and_no_network(
    client: TestClient, tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = import_and_scan(client, build_context_repo(tmp_path))

    def fail(*args, **kwargs):
        raise AssertionError("context building must not open network connections")

    monkeypatch.setattr(socket, "create_connection", fail)
    monkeypatch.setattr(urllib.request, "urlopen", fail)

    connection = connect(settings)
    try:
        payload = build_context(
            connection,
            repo["id"],
            settings,
            question="calculate_total",
            search_type="symbol",
        )
    finally:
        connection.close()

    assert payload["selected_evidence"]
    assert payload["completeness"] in {"complete", "partial"}


def test_unknown_repository_and_budget_validation(client: TestClient) -> None:
    assert (
        client.post("/api/v1/repos/9999/context", json={"question": "x"}).status_code
        == 404
    )
    # Repo 1 is not created here; validation errors are raised before lookup.
    assert (
        client.post(
            "/api/v1/repos/1/context",
            json={"question": "x", "context_budget": {"max_items": 0}},
        ).status_code
        == 422
    )
