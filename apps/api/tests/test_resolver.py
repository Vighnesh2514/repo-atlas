"""Import resolution tests against a synthetic repository layout."""

from __future__ import annotations

from pathlib import Path

from app.analysis.resolver import ImportResolver


def build_resolver(tmp_path: Path) -> ImportResolver:
    (tmp_path / "tsconfig.json").write_text(
        """
        {
          // JSONC: comments and trailing commas are allowed
          "compilerOptions": {
            "baseUrl": "./",
            "paths": {
              "@/*": ["src/*"],
            },
          },
        }
        """,
        encoding="utf-8",
    )

    relative_paths = [
        "src/app.ts",
        "src/utils.ts",
        "src/x.ts",
        "src/components/index.ts",
        "src/app.py",
        "src/pkg/mod.py",
        "src/shared.py",
        "app/__init__.py",
        "app/services/__init__.py",
        "app/services/users.py",
        "pkg/__init__.py",
        "pkg/mod.py",
        "pkg/helpers.py",
        "shared.py",
        "README.md",
    ]
    for rel in relative_paths:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")

    files = {rel: index for index, rel in enumerate(relative_paths, start=1)}
    return ImportResolver(tmp_path, list(files))


def test_relative_typescript_import(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("src/app.ts", "./utils", "typescript")

    assert result.status == "resolved"
    assert result.target_path == "src/utils.ts"
    assert result.confidence == "verified"
    assert result.method == "relative"


def test_relative_index_import_is_estimated(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("src/app.ts", "./components", "typescript")

    assert result.status == "resolved"
    assert result.target_path == "src/components/index.ts"
    assert result.confidence == "estimated"
    assert result.method == "index_file"


def test_ts_esm_import_maps_js_to_ts(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("src/app.ts", "./x.js", "typescript")

    assert result.status == "resolved"
    assert result.target_path == "src/x.ts"


def test_tsconfig_path_alias(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("src/app.ts", "@/utils", "typescript")

    assert result.status == "resolved"
    assert result.target_path == "src/utils.ts"
    assert result.confidence == "estimated"
    assert result.method == "tsconfig_paths"


def test_unconfigured_alias_is_unresolved(tmp_path: Path) -> None:
    resolver = ImportResolver(tmp_path, ["src/app.ts"])
    result = resolver.resolve("src/app.ts", "~/utils", "typescript")

    assert result.status == "unresolved"


def test_external_and_builtin_packages(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)

    assert resolver.resolve("src/app.ts", "react", "typescript").status == "external"
    assert resolver.resolve("src/app.ts", "node:path", "typescript").status == "external"


def test_unresolved_relative_import(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("src/app.ts", "./missing", "typescript")

    assert result.status == "unresolved"
    assert result.target_path is None


def test_relative_import_cannot_escape_repository(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("src/app.ts", "../../../etc/passwd", "typescript")

    assert result.status == "unresolved"


def test_python_relative_import(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("pkg/mod.py", ".helpers", "python")

    assert result.status == "resolved"
    assert result.target_path == "pkg/helpers.py"


def test_python_from_package_import_submodule(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("pkg/mod.py", "app.services", "python", "users")

    assert result.status == "resolved"
    assert result.target_path == "app/services/users.py"
    assert result.method == "python_module"


def test_python_package_init_fallback(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("pkg/mod.py", "app.services", "python")

    assert result.status == "resolved"
    assert result.target_path == "app/services/__init__.py"


def test_python_stdlib_and_third_party_are_external(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)

    assert resolver.resolve("pkg/mod.py", "json", "python").status == "external"
    assert resolver.resolve("pkg/mod.py", "requests", "python").status == "external"


def test_python_missing_local_module_is_unresolved(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("pkg/mod.py", "app.missing", "python")

    assert result.status == "unresolved"
    assert "local package" in result.reason


def test_python_src_layout(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("src/app.py", "pkg.mod", "python")

    # Both root and src layouts contain pkg/mod.py, so the resolver is honest.
    assert result.status == "ambiguous"


def test_ambiguous_import_across_roots(tmp_path: Path) -> None:
    resolver = build_resolver(tmp_path)
    result = resolver.resolve("pkg/mod.py", "shared", "python")

    assert result.status == "ambiguous"
    assert "More than one" in result.reason
