"""Reproducible benchmarks for the Phase 9.3 incremental indexing pipeline.

Everything runs in a temporary directory: a generated fixture repository, an
isolated SQLite database, and an isolated staging directory. The live RepoAtlas
checkout is never scanned, modified, or used as a data directory.

Usage (from ``apps/api``):

    ..\\..\\.venv\\Scripts\\python.exe -m benchmarks.incremental_indexing --size small
    ..\\..\\.venv\\Scripts\\python.exe -m benchmarks.incremental_indexing --size large
    ..\\..\\.venv\\Scripts\\python.exe -m benchmarks.incremental_indexing --size both --repetitions 2

Each repetition builds a fresh fixture and replays the same scenario sequence,
so every measurement starts from the same state. Fixture generation and app
startup are excluded from scan timings. No run is discarded: individual values,
medians, minima and maxima are all reported, and correctness failures are
reported alongside timings.

Memory (RSS) and CPU time are not measured; the harness reports them as
unavailable rather than estimating.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import traceback
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.analysis.graph import (
    GraphLimits,
    neighborhood_payload,
    statistics_payload,
)
from app.analysis.graph_cache import get_repository_graph
from app.core.config import Settings, build_settings
from app.db.connection import connect
from app.indexer.service import is_scanning
from app.main import create_app
from app.services.search import search_repository

TERMINAL = {"completed", "failed", "cancelled"}

# (packages, modules_per_package, ts_modules, unsupported)
FIXTURE_SIZES = {
    "tiny": (2, 4, 4, 2),
    "small": (12, 10, 15, 10),
    "large": (100, 16, 200, 30),
}

TARGET_MODIFY = 50
TARGET_NEW = 20
TARGET_DELETE = 10
TARGET_RENAME = 5


# --------------------------------------------------------------------------- fixture


@dataclass(frozen=True)
class FixtureSpec:
    size: str
    total_files: int
    parseable_files: int
    directories: int
    python_files: int
    modify_targets: tuple[str, ...]
    new_paths: tuple[str, ...]
    delete_targets: tuple[str, ...]
    rename_pairs: tuple[tuple[str, str], ...]
    config_importer: str
    config_old_target: str
    config_new_target: str


def _python_module(package: int, index: int) -> str:
    previous = f"from pkg_{package}.mod_{index - 1} import value_{index - 1}\n" if index else ""
    base = f"value_{index - 1}" if index else "0"
    return (
        f"{previous}"
        f"def func_{package}_{index}(value):\n"
        f"    return {base} + value\n"
        f"\n"
        f"class Klass_{package}_{index}:\n"
        f"    attribute = {index}\n"
        f"\n"
        f"value_{index} = {index}\n"
    )


def _ts_module(index: int) -> str:
    return f"export const value{index} = {index};\n"


def _ts_app(index: int) -> str:
    return (
        f'import {{ value{index} }} from "./mod_{index}";\n'
        f"export const app{index} = value{index} + 1;\n"
    )


def _pick_targets(python_paths: list[str], requested: int, floor: int) -> list[str]:
    count = min(requested, max(floor, len(python_paths) // 2))
    return python_paths[:count]


def build_fixture(root: Path, size: str = "small") -> FixtureSpec:
    """Generate a deterministic repository fixture and return its dimensions."""
    packages, modules, ts_modules, unsupported = FIXTURE_SIZES[size]
    root.mkdir(parents=True, exist_ok=True)
    standard_dirs = 0
    total = 0

    for package in range(packages):
        directory = root / f"pkg_{package}"
        directory.mkdir(exist_ok=True)
        standard_dirs += 1
        (directory / "__init__.py").write_text("", encoding="utf-8")
        total += 1
        for index in range(modules):
            (directory / f"mod_{index}.py").write_text(
                _python_module(package, index), encoding="utf-8"
            )
            total += 1

    src = root / "src"
    src.mkdir(exist_ok=True)
    standard_dirs += 1
    for index in range(ts_modules):
        (src / f"mod_{index}.ts").write_text(_ts_module(index), encoding="utf-8")
        total += 1
    for index in range(ts_modules):
        (src / f"app_{index}.ts").write_text(_ts_app(index), encoding="utf-8")
        total += 1

    # Resolver-configuration fixture: one importer whose alias target can flip.
    (src / "libA").mkdir(exist_ok=True)
    (src / "libB").mkdir(exist_ok=True)
    standard_dirs += 2
    (src / "libA" / "util.ts").write_text("export const util = 'A';\n", encoding="utf-8")
    (src / "libB" / "util.ts").write_text("export const util = 'B';\n", encoding="utf-8")
    total += 2
    (src / "config_target.ts").write_text(
        'import { util } from "@lib/util";\nexport const target = util;\n', encoding="utf-8"
    )
    total += 1
    (src / "tsconfig.json").write_text(
        json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["libA/*"]}}}),
        encoding="utf-8",
    )
    total += 1

    for index in range(unsupported):
        (root / f"notes_{index}.txt").write_text(f"notes {index}\n", encoding="utf-8")
        total += 1
    (root / "README.md").write_text("# benchmark fixture\n", encoding="utf-8")
    total += 1

    parseable = total - unsupported - 2  # README and tsconfig are not parsed

    python_paths = [
        f"pkg_{package}/mod_{index}.py"
        for package in range(packages)
        for index in range(modules)
    ]
    modify_targets = _pick_targets(python_paths, TARGET_MODIFY, 1)
    remaining = python_paths[len(modify_targets) :]
    delete_targets = tuple(remaining[: min(TARGET_DELETE, max(1, len(remaining) // 4))])
    remaining = remaining[len(delete_targets) :]
    rename_count = min(TARGET_RENAME, max(1, len(remaining) // 2)) if remaining else 0
    rename_pairs = tuple(
        (remaining[offset], f"pkg_0/renamed_{offset}.py") for offset in range(rename_count)
    )
    new_count = min(TARGET_NEW, max(1, len(python_paths) // 4))
    new_paths = tuple(f"pkg_0/added_{index}.py" for index in range(new_count))

    return FixtureSpec(
        size=size,
        total_files=total,
        parseable_files=parseable,
        directories=standard_dirs,  # repository-relative (root excluded)
        python_files=len(python_paths),
        modify_targets=tuple(modify_targets),
        new_paths=new_paths,
        delete_targets=delete_targets,
        rename_pairs=rename_pairs,
        config_importer="src/config_target.ts",
        config_old_target="src/libA/util.ts",
        config_new_target="src/libB/util.ts",
    )


def modify_files(root: Path, spec: FixtureSpec) -> None:
    for path in spec.modify_targets:
        target = root / path
        target.write_text(
            target.read_text(encoding="utf-8") + "\n# modified for benchmark\n",
            encoding="utf-8",
        )


def add_files(root: Path, spec: FixtureSpec) -> None:
    for path in spec.new_paths:
        (root / path).write_text("def added(value):\n    return value\n", encoding="utf-8")


def delete_files(root: Path, spec: FixtureSpec) -> None:
    for path in spec.delete_targets:
        (root / path).unlink(missing_ok=True)


def rename_files(root: Path, spec: FixtureSpec) -> None:
    for old, new in spec.rename_pairs:
        (root / old).rename(root / new)


def change_config(root: Path) -> None:
    (root / "src" / "tsconfig.json").write_text(
        json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["libB/*"]}}}),
        encoding="utf-8",
    )


# --------------------------------------------------------------------------- logging


class ScanEventCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []

    def emit(self, record: logging.LogRecord) -> None:
        event = getattr(record, "event", None)
        if event not in {"scan_completed", "scan_cancelled", "scan_post_publication_failed"}:
            return
        self.events.append(dict(record.__dict__))


@contextmanager
def capture_scan_events():
    capture = ScanEventCapture()
    logger = logging.getLogger("app.indexer.service")
    logger.addHandler(capture)
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    try:
        yield capture
    finally:
        logger.removeHandler(capture)
        logger.setLevel(previous_level)


# --------------------------------------------------------------------------- measurement


@dataclass
class ScanMeasurement:
    scenario: str
    wall_ms: float
    server_ms: float | None
    run: dict[str, Any] | None
    event: dict[str, Any] | None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario,
            "wall_ms": round(self.wall_ms, 2),
            "server_ms": None if self.server_ms is None else round(self.server_ms, 2),
            "status": None if self.run is None else self.run.get("status"),
            "run_id": None if self.run is None else self.run.get("id"),
            "truncated": None if self.run is None else self.run.get("truncated"),
            "event": _scan_fields(self.event),
            "error": self.error,
        }


def _scan_fields(event: dict[str, Any] | None) -> dict[str, Any] | None:
    if event is None:
        return None
    keys = (
        "files",
        "files_new",
        "files_modified",
        "files_deleted",
        "files_unchanged",
        "files_parsed",
        "files_parse_failed",
        "reresolve_importers",
        "config_changed",
        "discover_ms",
        "hash_ms",
        "staging_ms",
        "publish_ms",
        "total_ms",
    )
    return {key: event.get(key) for key in keys if key in event}


def wait_for_scan(client: TestClient, repo_id: int, timeout: float = 900.0) -> dict[str, Any]:
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        run = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
        if run is not None and run["status"] in TERMINAL:
            return run
        time.sleep(0.02)
    raise TimeoutError(f"scan for repository {repo_id} did not finish")


def run_scan(
    client: TestClient, capture: ScanEventCapture, repo_id: int, scenario: str
) -> ScanMeasurement:
    capture.events.clear()
    started = time.perf_counter()
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    if response.status_code != 202:
        return ScanMeasurement(scenario, 0.0, None, None, None, f"scan start {response.status_code}")
    run = wait_for_scan(client, repo_id)
    wall_ms = (time.perf_counter() - started) * 1000
    # The run is marked completed by the publication transaction, while the
    # scan_completed log (with phase timings) is emitted just after. Wait for it
    # so server timings are not silently missing.
    event = next(
        (item for item in capture.events if item.get("event") == "scan_completed"), None
    )
    deadline = time.perf_counter() + 5.0
    while (
        event is None
        and run["status"] == "completed"
        and time.perf_counter() < deadline
    ):
        time.sleep(0.005)
        event = next(
            (item for item in capture.events if item.get("event") == "scan_completed"),
            None,
        )
    server_ms = float(event["total_ms"]) if event and "total_ms" in event else None
    error = None if run["status"] == "completed" else run.get("error_message") or run["status"]
    return ScanMeasurement(scenario, wall_ms, server_ms, run, event, error)


# --------------------------------------------------------------------------- workspace


@dataclass
class Workspace:
    root: Path
    repo: Path
    data: Path
    settings: Settings
    spec: FixtureSpec

    @classmethod
    def create(cls, size: str) -> "Workspace":
        root = Path(tempfile.mkdtemp(prefix=f"repoatlas-bench-{size}-"))
        repo = root / "repo"
        data = root / "data"
        spec = build_fixture(repo, size)
        # Warm the OS file cache so the first scan is not dominated by one-off
        # read/antivirus costs from freshly written files. Generation time is
        # still excluded from all measurements.
        for path in repo.rglob("*"):
            if path.is_file():
                path.read_bytes()
        settings = build_settings(
            environment="test", log_level="WARNING", log_json=False, data_dir=data
        )
        return cls(root=root, repo=repo, data=data, settings=settings, spec=spec)

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def integrity_error(settings: Settings, repo_id: int) -> str | None:
    with closing(connect(settings.database_path)) as connection:
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            return "foreign key violation"
        try:
            connection.execute(
                "INSERT INTO code_chunks_fts(code_chunks_fts) VALUES('integrity-check')"
            )
        except sqlite3.DatabaseError as exc:
            return f"FTS integrity failure: {exc}"
        orphans = connection.execute(
            "SELECT COUNT(*) FROM symbols WHERE file_id NOT IN (SELECT id FROM files)"
        ).fetchone()[0]
        if orphans:
            return "orphan symbols"
    return None


# --------------------------------------------------------------------------- scenarios


def _generation(client: TestClient, repo_id: int) -> int:
    return int(client.get(f"/api/v1/repos/{repo_id}").json()["index_generation"])


def _file_count(client: TestClient, repo_id: int) -> int:
    return int(client.get(f"/api/v1/repos/{repo_id}").json()["file_count"])


def _check(condition: bool, message: str, failures: list[str]) -> None:
    if not condition:
        failures.append(message)


def _paths(connection: sqlite3.Connection, repo_id: int) -> set[str]:
    return {
        str(row["rel_path"])
        for row in connection.execute(
            "SELECT rel_path FROM files WHERE repo_id = ?", (repo_id,)
        )
    }


def run_sequence(size: str) -> dict[str, Any]:
    """Run one full scenario sequence against a fresh isolated workspace."""
    workspace = Workspace.create(size)
    spec = workspace.spec
    result: dict[str, Any] = {
        "size": size,
        "fixture": {
            "total_files": spec.total_files,
            "parseable_files": spec.parseable_files,
            "python_files": spec.python_files,
            "directories": spec.directories,
            "modify_count": len(spec.modify_targets),
            "new_count": len(spec.new_paths),
            "delete_count": len(spec.delete_targets),
            "rename_count": len(spec.rename_pairs),
        },
        "scans": [],
        "graph": {},
        "search": {},
    }
    failures: list[str] = []
    try:
        with capture_scan_events() as capture:
            with TestClient(create_app(workspace.settings)) as client:
                response = client.post("/api/v1/repos", json={"path": str(workspace.repo)})
                if response.status_code != 201:
                    failures.append(f"repository import failed: {response.status_code}")
                    return {**result, "failures": failures}
                repo_id = int(response.json()["id"])
                expected_files = spec.total_files

                def scan(scenario: str) -> ScanMeasurement:
                    measurement = run_scan(client, capture, repo_id, scenario)
                    result["scans"].append(measurement.as_dict())
                    _check(
                        measurement.run is not None
                        and measurement.run["status"] == "completed",
                        f"{scenario}: scan did not complete",
                        failures,
                    )
                    return measurement

                initial = scan("initial")
                _check(_file_count(client, repo_id) == expected_files, "initial file count", failures)
                _check(
                    initial.event is not None and int(initial.event.get("files_parsed", 0)) > 0,
                    "initial scan parsed no files",
                    failures,
                )

                generation_before = _generation(client, repo_id)
                unchanged = scan("unchanged")
                _check(_file_count(client, repo_id) == expected_files, "unchanged file count", failures)
                _check(
                    _generation(client, repo_id) == generation_before + 1,
                    "unchanged generation",
                    failures,
                )
                if unchanged.event:
                    _check(
                        int(unchanged.event.get("files_modified", -1)) == 0
                        and int(unchanged.event.get("files_new", -1)) == 0
                        and int(unchanged.event.get("files_deleted", -1)) == 0
                        and int(unchanged.event.get("files_parsed", -1)) == 0
                        and int(unchanged.event.get("files_unchanged", -1)) == expected_files,
                        "unchanged scan reprocessed files",
                        failures,
                    )

                modify_files(workspace.repo, spec)
                modified = scan("modify")
                _check(
                    modified.event is not None
                    and int(modified.event.get("files_modified", -1)) == len(spec.modify_targets),
                    "modify: wrong files_modified",
                    failures,
                )
                _check(
                    modified.event is not None
                    and int(modified.event.get("files_parsed", -1)) == len(spec.modify_targets),
                    "modify: wrong files_parsed",
                    failures,
                )
                _check(_file_count(client, repo_id) == expected_files, "modify file count", failures)

                add_files(workspace.repo, spec)
                added = scan("add")
                expected_files += len(spec.new_paths)
                _check(
                    added.event is not None
                    and int(added.event.get("files_new", -1)) == len(spec.new_paths),
                    "add: wrong files_new",
                    failures,
                )
                _check(
                    added.event is not None
                    and int(added.event.get("files_parsed", -1)) == len(spec.new_paths),
                    "add: wrong files_parsed",
                    failures,
                )
                _check(_file_count(client, repo_id) == expected_files, "add file count", failures)

                delete_files(workspace.repo, spec)
                deleted = scan("delete")
                expected_files -= len(spec.delete_targets)
                _check(
                    deleted.event is not None
                    and int(deleted.event.get("files_deleted", -1)) == len(spec.delete_targets),
                    "delete: wrong files_deleted",
                    failures,
                )
                _check(_file_count(client, repo_id) == expected_files, "delete file count", failures)

                rename_files(workspace.repo, spec)
                renamed = scan("rename")
                _check(
                    renamed.event is not None
                    and int(renamed.event.get("files_new", -1)) == len(spec.rename_pairs)
                    and int(renamed.event.get("files_deleted", -1)) == len(spec.rename_pairs),
                    "rename: delete+new mismatch",
                    failures,
                )
                _check(_file_count(client, repo_id) == expected_files, "rename file count", failures)

                change_config(workspace.repo)
                config = scan("config")
                _check(
                    config.event is not None and bool(config.event.get("config_changed")),
                    "config: change not detected",
                    failures,
                )
                _check(
                    config.event is not None
                    and bool(config.event.get("reresolve_importers")),
                    "config: importers not re-resolved",
                    failures,
                )
                _check(
                    config.event is not None
                    and int(config.event.get("files_parsed", -1)) == 0,
                    "config: parsed files when only config changed",
                    failures,
                )

                with closing(connect(workspace.settings.database_path)) as connection:
                    paths = _paths(connection, repo_id)
                    edge = connection.execute(
                        """
                        SELECT f.rel_path AS dst_path
                        FROM edges e
                        JOIN files src ON src.id = e.src_file_id
                        LEFT JOIN files f ON f.id = e.dst_file_id
                        WHERE src.repo_id = ? AND src.rel_path = ?
                        """,
                        (repo_id, spec.config_importer),
                    ).fetchone()
                for old, _new in spec.rename_pairs:
                    _check(old not in paths, f"renamed old path present: {old}", failures)
                for _old, new in spec.rename_pairs:
                    _check(new in paths, f"renamed new path missing: {new}", failures)
                for path in spec.delete_targets:
                    _check(path not in paths, f"deleted path present: {path}", failures)
                _check(
                    edge is not None and edge["dst_path"] == spec.config_new_target,
                    "config: importer still resolves to the old target",
                    failures,
                )

                graph_error = measure_graph_and_search(workspace, repo_id, result)
                if graph_error:
                    failures.append(graph_error)

                cancel = measure_cancellation(client, repo_id, workspace.settings)
                result["cancel"] = cancel
                if cancel.get("error"):
                    failures.append(cancel["error"])

                truncated = measure_truncated(workspace, repo_id, capture, expected_files)
                result["scans"].append(truncated.as_dict())
                if truncated.run is None or not truncated.run.get("truncated"):
                    failures.append("truncated: scan was not truncated")
                if truncated.error:
                    failures.append(f"truncated: {truncated.error}")
                if _file_count(client, repo_id) != expected_files:
                    failures.append("truncated: file count changed (unseen files deleted)")

        error = integrity_error(workspace.settings, repo_id)
        if error:
            failures.append(error)
    except Exception:
        failures.append(traceback.format_exc(limit=8))
    finally:
        workspace.cleanup()

    result["failures"] = failures
    return result


def measure_truncated(
    workspace: Workspace,
    repo_id: int,
    capture: ScanEventCapture,
    expected_files: int,
) -> ScanMeasurement:
    """Scan with a small file cap and verify unseen files are not deleted."""
    cap = max(1, min(50, expected_files // 2))
    truncated_settings = build_settings(
        environment="test",
        log_level="WARNING",
        log_json=False,
        data_dir=workspace.data,
        max_files=cap,
    )
    with TestClient(create_app(truncated_settings)) as client:
        result = run_scan(client, capture, repo_id, "truncated")
    return result


def measure_graph_and_search(
    workspace: Workspace, repo_id: int, result: dict[str, Any]
) -> str | None:
    with closing(connect(workspace.settings.database_path)) as connection:
        started = time.perf_counter()
        view = get_repository_graph(connection, repo_id)
        result["graph"]["first_build_ms"] = round((time.perf_counter() - started) * 1000, 2)

        started = time.perf_counter()
        cached = get_repository_graph(connection, repo_id)
        result["graph"]["cached_ms"] = round((time.perf_counter() - started) * 1000, 2)
        if cached.generation != view.generation:
            return "cached graph generation mismatch"
        result["graph"]["generation"] = view.generation
        result["graph"]["nodes"] = len(view.nodes)

        started = time.perf_counter()
        statistics_payload(view)
        result["graph"]["statistics_ms"] = round((time.perf_counter() - started) * 1000, 2)

        seed = next(
            (node_id for node_id in view.graph.nodes if view.graph.degree(node_id) > 0),
            next(iter(view.nodes), None),
        )
        if seed is not None:
            started = time.perf_counter()
            neighborhood_payload(
                view,
                seed,
                depth=1,
                direction="both",
                limits=GraphLimits(max_nodes=100, max_edges=200),
            )
            result["graph"]["neighborhood_ms"] = round(
                (time.perf_counter() - started) * 1000, 2
            )

        indexed = int(
            connection.execute(
                "SELECT COUNT(*) FROM files WHERE repo_id = ?", (repo_id,)
            ).fetchone()[0]
        )
        if len(view.nodes) != indexed:
            return "graph node count does not match indexed files"

        searches = {
            "filename_ms": ("mod_1", "filename"),
            "symbol_ms": ("func_0_1", "symbol"),
            "fts_ms": ("return value", "code"),
        }
        for key, (query, search_type) in searches.items():
            started = time.perf_counter()
            payload = search_repository(
                connection,
                repo_id,
                workspace.settings,
                query=query,
                search_type=search_type,
                language=None,
                directory=None,
                page=1,
                page_size=20,
            )
            result["search"][key] = round((time.perf_counter() - started) * 1000, 2)
            if not payload.get("results"):
                return f"{search_type} search returned no results for {query!r}"
    return None


def measure_cancellation(
    client: TestClient, repo_id: int, settings: Settings
) -> dict[str, Any]:
    before_generation = _generation(client, repo_id)
    before_files = _file_count(client, repo_id)
    response = client.post(f"/api/v1/repos/{repo_id}/scan")
    if response.status_code != 202:
        return {"error": f"cancel workload start failed: {response.status_code}"}
    run_id = int(response.json()["run_id"])
    cancel_started = time.perf_counter()
    cancel = client.post(f"/api/v1/repos/{repo_id}/scan/cancel", json={"run_id": run_id})
    cancel_latency_ms = (time.perf_counter() - cancel_started) * 1000
    if cancel.status_code != 202:
        while is_scanning(repo_id):
            time.sleep(0.01)
        return {
            "outcome": "too_late",
            "http_status": cancel.status_code,
            "cancel_request_ms": round(cancel_latency_ms, 2),
            "error": "scan completed before cancellation could be accepted",
        }
    while is_scanning(repo_id):
        time.sleep(0.01)
    termination_ms = (time.perf_counter() - cancel_started) * 1000
    final = client.get(f"/api/v1/repos/{repo_id}/scan").json()["run"]
    outcome = {
        "outcome": "accepted",
        "http_status": cancel.status_code,
        "cancel_request_ms": round(cancel_latency_ms, 2),
        "accepted_to_idle_ms": round(termination_ms, 2),
        "final_status": None if final is None else final["status"],
        "published": _generation(client, repo_id) > before_generation,
    }
    if final is None or final["status"] != "cancelled":
        outcome["error"] = f"unexpected final status {None if final is None else final['status']}"
    if outcome["published"]:
        outcome["error"] = "cancelled run published a new generation"
    if _file_count(client, repo_id) != before_files:
        outcome["error"] = "cancelled run changed the published file count"
    return outcome


# --------------------------------------------------------------------------- aggregation


def _stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"samples": 0}
    return {
        "samples": len(values),
        "median": round(statistics.median(values), 2),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
        "values": [round(value, 2) for value in values],
    }


def aggregate(runs: list[dict[str, Any]]) -> dict[str, Any]:
    scenarios: dict[str, dict[str, Any]] = {}
    for run in runs:
        for scan in run.get("scans", []):
            entry = scenarios.setdefault(scan["scenario"], {"wall_ms": [], "server_ms": []})
            entry["wall_ms"].append(scan["wall_ms"])
            if scan["server_ms"] is not None:
                entry["server_ms"].append(scan["server_ms"])

    summary = {
        name: {
            "repetitions": len(entry["wall_ms"]),
            "wall_ms": _stats(entry["wall_ms"]),
            "server_ms": _stats(entry["server_ms"]),
        }
        for name, entry in scenarios.items()
    }

    graph = {
        key: _stats([run["graph"][key] for run in runs if key in run.get("graph", {})])
        for key in ["first_build_ms", "cached_ms", "statistics_ms", "neighborhood_ms"]
    }
    search = {
        key: _stats([run["search"][key] for run in runs if key in run.get("search", {})])
        for key in ["filename_ms", "symbol_ms", "fts_ms"]
    }
    cancels = [run["cancel"] for run in runs if run.get("cancel")]
    cancel = {
        "samples": len(cancels),
        "cancel_request_ms": _stats(
            [item["cancel_request_ms"] for item in cancels if "cancel_request_ms" in item]
        ),
        "accepted_to_idle_ms": _stats(
            [item["accepted_to_idle_ms"] for item in cancels if "accepted_to_idle_ms" in item]
        ),
        "outcomes": [item.get("outcome") for item in cancels],
        "errors": [item["error"] for item in cancels if item.get("error")],
    }
    return {"scenarios": summary, "graph": graph, "search": search, "cancel": cancel}


# --------------------------------------------------------------------------- reporting


def environment() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "cpu_count": os.cpu_count(),
    }


def render_report(payload: dict[str, Any]) -> str:
    lines = [
        "# RepoAtlas Phase 9.3 incremental indexing benchmark",
        "",
        "## Environment",
        f"- {payload['environment']['platform']}",
        f"- Python {payload['environment']['python']}, SQLite {payload['environment']['sqlite']}",
        f"- Logical CPUs: {payload['environment']['cpu_count']}",
        "- CPU time and RSS: unavailable (not measured)",
        "",
        "## Method",
        f"- Sizes: {', '.join(payload['sizes'])}",
        f"- Repetitions per size: {payload['repetitions']}",
        f"- Warm-up sequences: {payload['warmup']} (reported separately, excluded from medians)",
        "- Fresh generated fixture, database and staging directory per repetition",
        "- Fixture generation and app startup excluded from scan timings",
        "- Wall time: POST /scan until the terminal status. Server time: scanner `total_ms`.",
    ]
    for size, data in payload["results"].items():
        lines += [
            "",
            f"## Fixture: {size}",
            "",
            "```json",
            json.dumps(data["fixture"], indent=2),
            "```",
        ]
        if data["failures"]:
            lines += ["", "Correctness failures:"]
            lines += [f"- {failure}" for failure in data["failures"]]
        agg = data.get("aggregate") or {}
        lines += [
            "",
            "| Scenario | Reps | Wall median | Wall min | Wall max | Server median | Server min | Server max |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for name, stats in (agg.get("scenarios") or {}).items():
            wall = stats["wall_ms"]
            server = stats["server_ms"]
            lines.append(
                f"| {name} | {stats['repetitions']} | {wall['median']} ms | {wall['min']} ms | {wall['max']} ms | "
                f"{server.get('median', 'n/a')} ms | {server.get('min', 'n/a')} ms | {server.get('max', 'n/a')} ms |"
            )
        lines += ["", "| Operation | Samples | Median | Min | Max |", "|---|---|---|---|---|"]
        for key in ["first_build_ms", "cached_ms", "statistics_ms", "neighborhood_ms"]:
            stats = (agg.get("graph") or {}).get(key) or {}
            if stats.get("samples"):
                lines.append(
                    f"| graph {key} | {stats['samples']} | {stats['median']} ms | {stats['min']} ms | {stats['max']} ms |"
                )
        for key in ["filename_ms", "symbol_ms", "fts_ms"]:
            stats = (agg.get("search") or {}).get(key) or {}
            if stats.get("samples"):
                lines.append(
                    f"| search {key} | {stats['samples']} | {stats['median']} ms | {stats['min']} ms | {stats['max']} ms |"
                )
        cancel = agg.get("cancel") or {}
        if cancel:
            lines += ["", f"Cancellation outcomes: {cancel.get('outcomes')}"]
            for key in ["cancel_request_ms", "accepted_to_idle_ms"]:
                stats = cancel.get(key) or {}
                if stats.get("samples"):
                    lines.append(
                        f"- {key}: median {stats['median']} ms, min {stats['min']} ms, max {stats['max']} ms"
                    )
            lines += [f"- cancellation error: {error}" for error in cancel.get("errors", [])]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- entry point


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 9.3 incremental indexing benchmark")
    parser.add_argument("--size", choices=["tiny", "small", "large", "both"], default="small")
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument("--warmup", type=int, default=0)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.repetitions < 1:
        parser.error("--repetitions must be at least 1")
    sizes = ["small", "large"] if args.size == "both" else [args.size]

    payload: dict[str, Any] = {
        "environment": environment(),
        "sizes": sizes,
        "repetitions": args.repetitions,
        "warmup": args.warmup,
        "results": {},
    }
    warmup_runs: list[dict[str, Any]] = []
    for _ in range(args.warmup):
        for size in sizes:
            warmup_runs.append(run_sequence(size))
    payload["warmup_runs"] = warmup_runs

    for size in sizes:
        runs = [run_sequence(size) for _ in range(args.repetitions)]
        payload["results"][size] = {
            "fixture": runs[0]["fixture"],
            "runs": runs,
            "failures": [failure for run in runs for failure in run["failures"]],
            "aggregate": aggregate(runs),
        }

    report = render_report(payload)
    print(report)
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "benchmark-results.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
        (args.output / "benchmark-report.md").write_text(report, encoding="utf-8")
        print(f"written to {args.output}")

    return 0 if not any(data["failures"] for data in payload["results"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
