"""Generation guards on read endpoints that accept numeric file/symbol ids."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import graph as graph_api
from app.api.v1 import impact as impact_api
from app.core.config import Settings
from app.db.connection import connect
from tests.helpers import import_and_scan
from tests.test_incremental_indexing import rescan


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def build_repo(tmp_path: Path) -> Path:
    root = tmp_path / "generation-repo"
    write(root, "core.py", "def calculate(value):\n    return value + 1\n")
    write(root, "a.py", "from core import calculate\n\ndef use():\n    return calculate(1)\n")
    write(root, "b.py", "from a import use\n\ndef deeper():\n    return use()\n")
    return root


@pytest.fixture
def indexed(client: TestClient, tmp_path: Path) -> tuple[int, int, int, TestClient]:
    repo = import_and_scan(client, build_repo(tmp_path))
    repo_id = int(repo["id"])
    generation = int(client.get(f"/api/v1/repos/{repo_id}").json()["index_generation"])
    overview = client.get(f"/api/v1/repos/{repo_id}/graph").json()
    file_id = int(next(node for node in overview["nodes"] if node["path"] == "core.py")["id"])
    return repo_id, generation, file_id, client


def impact_url(repo_id: int, *, generation: int | None = None, symbol_id: int | None = None) -> str:
    query = ["path=core.py"]
    if generation is not None:
        query.append(f"generation={generation}")
    if symbol_id is not None:
        query.append(f"symbol_id={symbol_id}")
    return f"/api/v1/repos/{repo_id}/impact?{'&'.join(query)}"


def node_url(repo_id: int, file_id: int, generation: int | None = None) -> str:
    suffix = f"?generation={generation}" if generation is not None else ""
    return f"/api/v1/repos/{repo_id}/graph/nodes/{file_id}{suffix}"


def neighborhood_url(repo_id: int, file_id: int, generation: int | None = None) -> str:
    query = f"file_id={file_id}"
    if generation is not None:
        query += f"&generation={generation}"
    return f"/api/v1/repos/{repo_id}/graph/neighborhood?{query}"


def bump_generation(settings: Settings, repo_id: int) -> None:
    with closing(connect(settings.database_path)) as connection:
        connection.execute(
            "UPDATE repos SET index_generation = index_generation + 1 WHERE id = ?",
            (repo_id,),
        )
        connection.commit()


# ------------------------------------------------------------------ impact


def test_impact_accepts_matching_generation(indexed) -> None:
    repo_id, generation, _file_id, client = indexed

    response = client.get(impact_url(repo_id, generation=generation))

    assert response.status_code == 200, response.text
    assert response.json()["generation"] == generation


def test_impact_rejects_stale_generation(indexed) -> None:
    repo_id, generation, _file_id, client = indexed

    response = client.get(impact_url(repo_id, generation=generation + 5))

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "stale_generation"
    assert error["details"]["current_generation"] == generation


def test_impact_with_symbol_id_and_stale_generation(indexed) -> None:
    repo_id, generation, _file_id, client = indexed
    symbols = client.get(f"/api/v1/repos/{repo_id}/symbols?path=core.py").json()["symbols"]
    symbol_id = int(next(item for item in symbols if item["name"] == "calculate")["id"])

    ok = client.get(impact_url(repo_id, generation=generation, symbol_id=symbol_id))
    stale = client.get(impact_url(repo_id, generation=generation + 1, symbol_id=symbol_id))

    assert ok.status_code == 200, ok.text
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "stale_generation"


# ------------------------------------------------------------------ graph node


def test_graph_node_accepts_matching_generation(indexed) -> None:
    repo_id, generation, file_id, client = indexed

    response = client.get(node_url(repo_id, file_id, generation))

    assert response.status_code == 200, response.text
    assert response.json()["generation"] == generation
    assert response.json()["node"]["path"] == "core.py"


def test_graph_node_rejects_stale_generation(indexed) -> None:
    repo_id, generation, file_id, client = indexed

    response = client.get(node_url(repo_id, file_id, generation + 1))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "stale_generation"


# ------------------------------------------------------------------ neighborhood


def test_graph_neighborhood_accepts_matching_generation(indexed) -> None:
    repo_id, generation, file_id, client = indexed

    response = client.get(neighborhood_url(repo_id, file_id, generation))

    assert response.status_code == 200, response.text
    assert response.json()["generation"] == generation


def test_graph_neighborhood_rejects_stale_generation(indexed) -> None:
    repo_id, generation, file_id, client = indexed

    response = client.get(neighborhood_url(repo_id, file_id, generation + 1))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "stale_generation"


# ------------------------------------------------------- compatibility / errors


def test_omitted_generation_keeps_existing_behaviour(indexed) -> None:
    repo_id, _generation, file_id, client = indexed

    assert client.get(impact_url(repo_id)).status_code == 200
    assert client.get(node_url(repo_id, file_id)).status_code == 200
    assert client.get(neighborhood_url(repo_id, file_id)).status_code == 200


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/repos/99999/impact?path=core.py",
        "/api/v1/repos/99999/impact?path=core.py&generation=0",
        "/api/v1/repos/99999/graph/nodes/1",
        "/api/v1/repos/99999/graph/nodes/1?generation=0",
        "/api/v1/repos/99999/graph/neighborhood?file_id=1",
        "/api/v1/repos/99999/graph/neighborhood?file_id=1&generation=0",
    ],
)
def test_missing_repository_still_returns_404(client: TestClient, url: str) -> None:
    response = client.get(url)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "repository_not_found"


def test_generation_change_between_requests_is_detected(indexed) -> None:
    repo_id, generation, file_id, client = indexed
    assert client.get(node_url(repo_id, file_id, generation)).status_code == 200

    rescan(client, repo_id)
    current = int(client.get(f"/api/v1/repos/{repo_id}").json()["index_generation"])
    assert current == generation + 1

    assert client.get(node_url(repo_id, file_id, generation)).status_code == 409
    assert client.get(node_url(repo_id, file_id, current)).status_code == 200
    assert client.get(impact_url(repo_id, generation=current)).status_code == 200


# ------------------------------------------------------------- snapshot checks


def test_impact_generation_and_reads_share_one_snapshot(
    indexed, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_id, generation, _file_id, client = indexed
    original = impact_api.analyze_impact

    def publish_after_check(connection, repo, **kwargs):
        bump_generation(settings, repo)
        return original(connection, repo, **kwargs)

    monkeypatch.setattr(impact_api, "analyze_impact", publish_after_check)
    response = client.get(impact_url(repo_id, generation=generation))

    # The request was validated and answered from one snapshot: the generation
    # bumped behind it is not observed, so no false conflict and no mixed data.
    assert response.status_code == 200, response.text
    assert response.json()["generation"] == generation


def test_graph_node_generation_and_reads_share_one_snapshot(
    indexed, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_id, generation, file_id, client = indexed
    original = graph_api.get_repository_graph

    def publish_after_check(connection, repo):
        bump_generation(settings, repo)
        return original(connection, repo)

    monkeypatch.setattr(graph_api, "get_repository_graph", publish_after_check)
    response = client.get(node_url(repo_id, file_id, generation))

    assert response.status_code == 200, response.text
    assert response.json()["generation"] == generation


def test_graph_neighborhood_generation_and_reads_share_one_snapshot(
    indexed, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_id, generation, file_id, client = indexed
    original = graph_api.get_repository_graph

    def publish_after_check(connection, repo):
        bump_generation(settings, repo)
        return original(connection, repo)

    monkeypatch.setattr(graph_api, "get_repository_graph", publish_after_check)
    response = client.get(neighborhood_url(repo_id, file_id, generation))

    assert response.status_code == 200, response.text
    assert response.json()["generation"] == generation
