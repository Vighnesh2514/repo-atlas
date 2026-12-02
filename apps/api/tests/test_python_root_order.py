"""Python root ordering: stable across processes, and length priority is preserved."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.analysis.resolver import ImportResolver, derive_python_roots

API_ROOT = Path(__file__).resolve().parents[1]
HASH_SEEDS = tuple(range(8))

EQUAL_LENGTH_FILES = [
    "svc/a/__init__.py",
    "svc/a/m.py",
    "lib/b/__init__.py",
    "lib/b/n.py",
    "web/c/__init__.py",
    "web/c/o.py",
]


def run_under_seed(code: str, seed: int) -> str:
    env = {**os.environ, "PYTHONHASHSEED": str(seed)}
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=API_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


ROOTS_CODE = f"""
from app.analysis.resolver import derive_python_roots
print(",".join(derive_python_roots({EQUAL_LENGTH_FILES!r})))
"""

AMBIGUOUS_CODE = """
from pathlib import Path
from app.analysis.resolver import ImportResolver
files = [
    "lib/pkg/__init__.py",
    "lib/pkg/sub/x.py",
    "web/pkg/__init__.py",
    "web/pkg/sub/x.py",
    "app/use.py",
]
resolution = ImportResolver(Path("."), files).resolve("app/use.py", "pkg.sub.x", "python", "x")
print(resolution.status, "|", resolution.reason)
"""


def test_equal_length_roots_are_ordered_by_value() -> None:
    assert derive_python_roots(EQUAL_LENGTH_FILES) == ("", "lib", "svc", "web")


@pytest.mark.parametrize("seed", HASH_SEEDS)
def test_equal_length_roots_are_identical_for_every_hash_seed(seed: int) -> None:
    assert run_under_seed(ROOTS_CODE, seed) == ",".join(("", "lib", "svc", "web"))


def test_different_length_roots_keep_length_priority() -> None:
    files = [
        "long/root/p/__init__.py",
        "long/root/p/m.py",
        "mid/q/__init__.py",
        "mid/q/n.py",
        "x/r/__init__.py",
        "x/r/o.py",
    ]

    assert derive_python_roots(files) == ("", "x", "mid", "long/root")


def test_root_order_does_not_depend_on_input_order() -> None:
    forward = derive_python_roots(EQUAL_LENGTH_FILES)
    backward = derive_python_roots(list(reversed(EQUAL_LENGTH_FILES)))

    assert forward == backward


@pytest.mark.parametrize("seed", HASH_SEEDS)
def test_overlapping_package_roots_resolve_consistently_across_processes(seed: int) -> None:
    expected = (
        "ambiguous | More than one repository file matches this import: "
        "lib/pkg/sub/x.py, web/pkg/sub/x.py"
    )

    assert run_under_seed(AMBIGUOUS_CODE, seed) == expected


def test_overlapping_roots_resolve_the_same_way_on_repeated_builds() -> None:
    files = [
        "lib/pkg/__init__.py",
        "lib/pkg/sub/x.py",
        "web/pkg/__init__.py",
        "web/pkg/sub/x.py",
        "app/use.py",
    ]

    results = {
        ImportResolver(Path("."), files)
        .resolve("app/use.py", "pkg.sub.x", "python", "x")
        .reason
        for _ in range(25)
    }

    assert len(results) == 1


def test_unique_match_target_is_independent_of_known_path_order() -> None:
    files = [
        "pkg/__init__.py",
        "pkg/mod.py",
        "lib/other.py",
        "app/use.py",
    ]

    forward = ImportResolver(Path("."), files).resolve("app/use.py", "pkg.mod", "python", "value")
    backward = ImportResolver(Path("."), list(reversed(files))).resolve(
        "app/use.py", "pkg.mod", "python", "value"
    )

    assert forward.status == backward.status == "resolved"
    assert forward.target_path == backward.target_path == "pkg/mod.py"
