"""Resolver membership is by canonical path. Integer ids never reach the resolver."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.analysis.resolver import ImportResolver, Resolution
from app.indexer.intelligence import IdImportTargets, PathImportTargets

FILES = [
    "src/a.ts",
    "src/b.ts",
    "src/lib/util.ts",
    "src/app/index.ts",
    "pkg/__init__.py",
    "pkg/mod.py",
    "pkg/use.py",
]


def write_tree(root: Path, paths: list[str]) -> None:
    for rel in paths:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("export const value = 1;\n" if rel.endswith(".ts") else "x = 1\n", encoding="utf-8")
    (root / "tsconfig.json").write_text(
        json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["src/lib/*"]}}}),
        encoding="utf-8",
    )


CASES: list[tuple[str, str, str, str | None]] = [
    ("src/a.ts", "./b", "typescript", None),
    ("src/a.ts", "@lib/util", "typescript", None),
    ("src/a.ts", "./lib/util", "typescript", None),
    ("src/a.ts", "./app", "typescript", None),
    ("src/a.ts", "./missing", "typescript", None),
    ("src/a.ts", "react", "typescript", None),
    ("pkg/use.py", "pkg.mod", "python", "value"),
    ("pkg/use.py", "pkg", "python", None),
    ("pkg/use.py", "os", "python", None),
    ("pkg/use.py", "nothere", "python", None),
    ("pkg/use.py", ".mod", "python", None),
]


def as_tuple(resolution: Resolution) -> tuple[object, ...]:
    return (
        resolution.status,
        resolution.target_path,
        resolution.confidence,
        resolution.method,
        resolution.reason,
    )


def test_resolver_resolves_from_paths_alone(tmp_path: Path) -> None:
    write_tree(tmp_path, FILES)
    resolver = ImportResolver(tmp_path, ["src/a.ts", "src/b.ts"])

    result = resolver.resolve("src/a.ts", "./b", "typescript")

    assert result.status == "resolved"
    assert result.target_path == "src/b.ts"


def test_path_targets_expose_no_integer_ids(tmp_path: Path) -> None:
    targets = PathImportTargets(["src/a.ts", "src/b.ts"])

    assert not hasattr(targets, "resolver_files")
    assert all(isinstance(path, str) for path in targets.resolver_paths())
    assert tuple(targets.resolver_paths()) == ("src/a.ts", "src/b.ts")


def test_id_targets_present_paths_in_their_original_order() -> None:
    targets = IdImportTargets({"src/z.ts": 7, "src/a.ts": 3})

    assert tuple(targets.resolver_paths()) == ("src/z.ts", "src/a.ts")
    assert targets.contains("src/a.ts")
    assert not targets.contains("src/missing.ts")


@pytest.mark.parametrize("importer,module,language,imported", CASES)
def test_id_and_path_inputs_produce_identical_resolutions(
    tmp_path: Path, importer: str, module: str, language: str, imported: str | None
) -> None:
    write_tree(tmp_path, FILES)
    by_id = ImportResolver(tmp_path, {path: index for index, path in enumerate(FILES, start=1)})
    by_path = ImportResolver(tmp_path, FILES)

    assert as_tuple(by_id.resolve(importer, module, language, imported)) == as_tuple(
        by_path.resolve(importer, module, language, imported)
    )


def test_fixture_covers_every_resolution_status(tmp_path: Path) -> None:
    write_tree(tmp_path, FILES)
    resolver = ImportResolver(tmp_path, FILES)
    statuses = {
        resolver.resolve(importer, module, language, imported).status
        for importer, module, language, imported in CASES
    }

    assert {"resolved", "unresolved", "external"} <= statuses


def test_tsconfig_alias_and_python_package_resolve_by_path(tmp_path: Path) -> None:
    write_tree(tmp_path, FILES)
    resolver = ImportResolver(tmp_path, FILES)

    alias = resolver.resolve("src/a.ts", "@lib/util", "typescript")
    assert alias.status == "resolved"
    assert alias.target_path == "src/lib/util.ts"

    module = resolver.resolve("pkg/use.py", "pkg.mod", "python", "value")
    assert module.status == "resolved"
    assert module.target_path == "pkg/mod.py"


def test_file_on_disk_but_not_in_known_paths_is_unresolved(tmp_path: Path) -> None:
    write_tree(tmp_path, FILES)
    resolver = ImportResolver(tmp_path, ["src/a.ts"])

    result = resolver.resolve("src/a.ts", "./b", "typescript")

    assert (tmp_path / "src" / "b.ts").exists()
    assert result.status == "unresolved"
    assert result.target_path is None


def test_other_repositorys_paths_cannot_resolve(tmp_path: Path) -> None:
    repo_one = tmp_path / "one"
    repo_two = tmp_path / "two"
    write_tree(repo_one, ["src/a.ts"])
    write_tree(repo_two, ["src/shared.ts"])

    resolver = ImportResolver(repo_one, ["src/a.ts"])
    result = resolver.resolve("src/a.ts", "./shared", "typescript")

    assert result.status == "unresolved"
    assert result.target_path is None
    assert not PathImportTargets(["src/a.ts"]).contains("src/shared.ts")


def test_exact_case_match_wins_over_the_case_fallback(tmp_path: Path) -> None:
    write_tree(tmp_path, ["src/A.ts", "src/a.ts", "src/b.ts"])
    resolver = ImportResolver(tmp_path, ["src/A.ts", "src/a.ts"])

    assert resolver.resolve("src/b.ts", "./a", "typescript").target_path == "src/a.ts"
    assert resolver.resolve("src/b.ts", "./A", "typescript").target_path == "src/A.ts"


def test_case_fallback_still_resolves_a_single_differently_cased_path(tmp_path: Path) -> None:
    write_tree(tmp_path, ["src/A.ts", "src/b.ts"])
    resolver = ImportResolver(tmp_path, ["src/A.ts", "src/b.ts"])

    result = resolver.resolve("src/b.ts", "./a", "typescript")

    assert result.status == "resolved"
    assert result.target_path == "src/A.ts"


def test_duplicate_exact_paths_are_tolerated_by_the_resolver(tmp_path: Path) -> None:
    write_tree(tmp_path, ["src/a.ts", "src/b.ts"])
    resolver = ImportResolver(tmp_path, ["src/a.ts", "src/a.ts", "src/b.ts"])

    assert resolver.resolve("src/a.ts", "./b", "typescript").target_path == "src/b.ts"


def test_path_targets_still_reject_normalised_duplicates() -> None:
    with pytest.raises(ValueError, match="not unique"):
        PathImportTargets(["src/a.ts", "src/./a.ts"])
