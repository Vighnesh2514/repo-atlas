"""Self-tests for the incremental indexing benchmark harness."""

from __future__ import annotations

import hashlib
from pathlib import Path

from benchmarks import incremental_indexing as bench


def fingerprint(root: Path) -> dict[str, str]:
    digests: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digests[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return digests


def test_fixture_generation_is_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "one"
    second = tmp_path / "two"

    spec_first = bench.build_fixture(first, "tiny")
    spec_second = bench.build_fixture(second, "tiny")

    assert spec_first == spec_second
    assert fingerprint(first) == fingerprint(second)


def test_fixture_dimensions_match_generated_files(tmp_path: Path) -> None:
    root = tmp_path / "fixture"
    spec = bench.build_fixture(root, "small")

    files = [path for path in root.rglob("*") if path.is_file()]
    assert len(files) == spec.total_files
    assert spec.parseable_files > 0
    assert spec.python_files == len(
        [path for path in files if path.suffix == ".py" and path.name != "__init__.py"]
    )
    assert spec.modify_targets and spec.new_paths and spec.delete_targets
    assert spec.rename_pairs

    # The fixture must exercise real parsing and import resolution.
    module = (root / "pkg_0" / "mod_1.py").read_text(encoding="utf-8")
    assert "def func_0_1" in module
    assert "from pkg_0.mod_0 import value_0" in module
    assert (root / "src" / "config_target.ts").is_file()
    assert (root / "src" / "tsconfig.json").is_file()


def test_tiny_sequence_verifies_every_scenario() -> None:
    result = bench.run_sequence("tiny")

    assert result["failures"] == []
    scenarios = {scan["scenario"] for scan in result["scans"]}
    assert {
        "initial",
        "unchanged",
        "modify",
        "add",
        "delete",
        "rename",
        "config",
        "truncated",
    } <= scenarios
    assert result["graph"]["first_build_ms"] >= 0
    assert result["graph"]["cached_ms"] >= 0
    assert result["graph"]["nodes"] > 0
    assert result["search"]["filename_ms"] >= 0
    assert result["search"]["symbol_ms"] >= 0
    assert result["search"]["fts_ms"] >= 0
    assert result["cancel"]["outcome"] in {"accepted", "too_late"}
