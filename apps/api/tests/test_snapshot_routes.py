"""Snapshot coverage for POST routes that only read, and provider-call safety."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ai import review as review_service
from app.ai.providers import ProviderError
from app.core.config import Settings
from app.db import session as session_module
from app.db.session import get_db, get_snapshot_db
from app.indexer.publication import publish
from app.indexer.staging import staging_database, staging_path
from app.main import create_app
from app.services import context as context_service
from tests.helpers import import_and_scan
from tests.test_ai_review import build_repo, configured_settings, modify_auth
from tests.test_publication import add_run, open_main, stage, stage_directories
from tests.test_read_snapshot import (
    RecordingConnection,
    counts,
    drain,
    generation,
    make_request,
)


def dependency_calls(dependant) -> set[object]:
    calls: set[object] = set()
    for dependency in dependant.dependencies:
        if dependency.call is not None:
            calls.add(dependency.call)
            calls |= dependency_calls(dependency)
    return calls


def iter_api_routes(routes) -> list:
    found = []
    for route in routes:
        included = getattr(route, "original_router", None)
        nested = getattr(route, "routes", None)
        if included is not None:
            found.extend(iter_api_routes(included.routes))
        elif nested:
            found.extend(iter_api_routes(nested))
        elif getattr(route, "path", None) and getattr(route, "methods", None):
            found.append(route)
    return found


def find_route(app: FastAPI, suffix: str, method: str):
    for route in iter_api_routes(app.routes):
        if route.path.endswith(suffix) and method in route.methods:
            return route
    raise AssertionError(f"No {method} route ending with {suffix!r}")


def publish_touch(
    main: sqlite3.Connection,
    settings: Settings,
    repo_id: int,
    root: Path,
    *,
    baseline: int,
    rel_path: str,
) -> None:
    """Publish the current on-disk content of one file as a new generation."""
    known_paths = [
        str(row["rel_path"])
        for row in main.execute("SELECT rel_path FROM files WHERE repo_id = ?", (repo_id,))
    ]
    directories = [
        str(row["rel_path"])
        for row in main.execute("SELECT rel_path FROM directories WHERE repo_id = ?", (repo_id,))
    ]
    run_id = add_run(main, repo_id)
    with staging_database(settings, repo_id, run_id) as staged:
        stage(staged, settings, repo_id, run_id, root, files={rel_path: ""}, known_paths=known_paths)
        stage_directories(staged, repo_id, directories)
        staged.commit()
        publish(
            main,
            staging_path(settings, repo_id, run_id),
            repo_id=repo_id,
            run_id=run_id,
            baseline_generation=baseline,
        )


@pytest.fixture
def routed(settings: Settings, tmp_path: Path):
    app_settings = configured_settings(settings)
    root = build_repo(tmp_path)
    app = create_app(app_settings)
    with TestClient(app) as client:
        repo = import_and_scan(client, root)
        status = client.get(f"/api/v1/repos/{repo['id']}/review/status").json()
        consent = client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": status["consent"]["config_fingerprint"],
                "acknowledge_source_transmission": True,
            },
        )
        assert consent.status_code == 200, consent.text
        main = open_main(app_settings)
        try:
            yield {"app": app, "client": client, "repo": repo, "root": root, "main": main}
        finally:
            main.close()


# ------------------------------------------------------------------ classification


def test_local_read_routes_use_the_snapshot_dependency(app: FastAPI) -> None:
    for suffix in ("/context", "/ai/preview", "/review/preview"):
        route = find_route(app, suffix, "POST")
        assert get_snapshot_db in dependency_calls(route.dependant), suffix


def test_write_and_provider_routes_use_the_plain_dependency(app: FastAPI) -> None:
    cases = [
        ("/ai/ask", "POST"),
        ("/review", "POST"),
        ("/ai/consent", "POST"),
        ("/ai/consent", "DELETE"),
        ("/repos", "POST"),
        ("/scan", "POST"),
    ]
    for suffix, method in cases:
        route = find_route(app, suffix, method)
        calls = dependency_calls(route.dependant)
        assert get_snapshot_db not in calls, (suffix, method)
        assert get_db in calls, (suffix, method)


# ------------------------------------------------------------------ dependency unit


def test_snapshot_dependency_pins_a_post_request(
    app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    created: list[RecordingConnection] = []
    original = session_module.connect

    def factory(path: Path) -> RecordingConnection:
        recorder = RecordingConnection(original(path))
        created.append(recorder)
        return recorder  # type: ignore[return-value]

    monkeypatch.setattr(session_module, "connect", factory)
    main = open_main(settings)
    try:
        repo_id = int(
            main.execute(
                "INSERT INTO repos (name, root_path, index_generation) VALUES ('pin', 'C:/pin', 3)"
            ).lastrowid
        )
        main.commit()

        generator = get_snapshot_db(make_request(app, "POST"))
        connection = next(generator)
        assert connection.statements[0] == "BEGIN"
        assert generation(connection, repo_id) == 3

        writer = open_main(settings)
        writer.execute("UPDATE repos SET index_generation = 4 WHERE id = ?", (repo_id,))
        writer.commit()
        writer.close()

        assert generation(connection, repo_id) == 3
        drain(generator)
        assert connection.commits == 1
        assert connection.in_transaction_at_close is False
    finally:
        main.close()


# ------------------------------------------------------------------ real endpoints


def test_post_context_keeps_one_generation_across_a_publication(
    routed: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    client: TestClient = routed["client"]
    main: sqlite3.Connection = routed["main"]
    settings: Settings = routed["app"].state.settings
    repo_id = int(routed["repo"]["id"])
    root: Path = routed["root"]

    started = threading.Event()
    proceed = threading.Event()
    observed: dict[str, int] = {}
    original = context_service.collect_search_hits
    calls = {"count": 0}

    def paused(connection, repo, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            observed["before"] = generation(connection, repo)
            started.set()
            assert proceed.wait(10), "publisher was not triggered"
            observed["after"] = generation(connection, repo)
        return original(connection, repo, **kwargs)

    monkeypatch.setattr(context_service, "collect_search_hits", paused)

    result: dict[str, object] = {}

    def call() -> None:
        result["response"] = client.post(
            f"/api/v1/repos/{repo_id}/context", json={"question": "login"}
        )

    worker = threading.Thread(target=call)
    worker.start()
    assert started.wait(10), "context request never reached the database"
    publish_touch(main, settings, repo_id, root, baseline=1, rel_path="auth.py")
    proceed.set()
    worker.join(10)

    assert not worker.is_alive()
    response = result["response"]
    assert response.status_code == 200, response.text
    assert observed == {"before": 1, "after": 1}
    assert response.json()["index_generation"] == 1


def test_review_preview_keeps_one_generation_across_a_publication(
    routed: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    client: TestClient = routed["client"]
    main: sqlite3.Connection = routed["main"]
    settings: Settings = routed["app"].state.settings
    repo_id = int(routed["repo"]["id"])
    root: Path = routed["root"]

    started = threading.Event()
    proceed = threading.Event()
    observed: dict[str, int] = {}
    original = review_service._prepare

    def paused(connection, repo, app_settings, **kwargs):
        observed["before"] = generation(connection, repo)
        started.set()
        assert proceed.wait(10), "publisher was not triggered"
        observed["after"] = generation(connection, repo)
        return original(connection, repo, app_settings, **kwargs)

    monkeypatch.setattr(review_service, "_prepare", paused)

    result: dict[str, object] = {}

    def call() -> None:
        result["response"] = client.post(
            f"/api/v1/repos/{repo_id}/review/preview", json={"scope": "working"}
        )

    worker = threading.Thread(target=call)
    worker.start()
    assert started.wait(10), "review preview never reached the database"
    publish_touch(main, settings, repo_id, root, baseline=1, rel_path="auth.py")
    proceed.set()
    worker.join(10)

    assert not worker.is_alive()
    response = result["response"]
    assert response.status_code == 200, response.text
    assert observed == {"before": 1, "after": 1}
    assert "payload_hash" in response.json()


def test_provider_call_runs_without_a_read_transaction(
    routed: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    client: TestClient = routed["client"]
    repo_id = int(routed["repo"]["id"])
    modify_auth(routed["root"])

    preview = client.post(f"/api/v1/repos/{repo_id}/review/preview", json={"scope": "working"})
    assert preview.status_code == 200, preview.text
    preview_hash = preview.json()["payload_hash"]

    connections: list[RecordingConnection] = []
    original_connect = session_module.connect

    def factory(path: Path) -> RecordingConnection:
        recorder = RecordingConnection(original_connect(path))
        connections.append(recorder)
        return recorder  # type: ignore[return-value]

    observed: dict[str, object] = {}

    class RecordingProvider:
        def complete(self, request):
            observed["in_transaction"] = connections[-1].in_transaction
            observed["statements"] = list(connections[-1].statements)
            raise ProviderError("provider_unavailable", "planned test failure")

    monkeypatch.setattr(session_module, "connect", factory)
    monkeypatch.setattr(review_service, "create_provider", lambda config: RecordingProvider())

    response = client.post(
        f"/api/v1/repos/{repo_id}/review",
        json={"scope": "working", "preview_hash": preview_hash},
    )

    assert observed["in_transaction"] is False
    assert "BEGIN" not in observed["statements"]
    assert response.status_code >= 500
    assert response.json()["error"]["code"] == "provider_unavailable"


def test_write_endpoints_are_unaffected(client: TestClient, sample_repo: Path) -> None:
    created = client.post("/api/v1/repos", json={"path": str(sample_repo)})
    assert created.status_code == 201, created.text
    repo_id = created.json()["id"]

    fetched = client.get(f"/api/v1/repos/{repo_id}")
    assert fetched.status_code == 200
    assert fetched.json()["index_generation"] == 0

    removed = client.delete(f"/api/v1/repos/{repo_id}")
    assert removed.status_code == 204
    assert client.get(f"/api/v1/repos/{repo_id}").status_code == 404


def test_context_error_closes_the_snapshot(client: TestClient) -> None:
    assert client.post("/api/v1/repos/999/context", json={"question": "x"}).status_code == 404
    assert client.get("/api/v1/repos").status_code == 200
