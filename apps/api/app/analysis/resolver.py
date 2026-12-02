"""Static import resolution.

Resolution never reads outside the repository: candidates are built from the
repository-relative path map, so an import cannot escape the root even if the
specifier contains ``..``. Unresolvable imports are stored as declarations with
an explicit status instead of being guessed.
"""

from __future__ import annotations

import posixpath
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from app.analysis.tsconfig import TsConfig, load_tsconfig

JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
_JS_ESM_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs"}
_PYTHON_ROOT_MARKERS = {
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "pipfile",
    "tox.ini",
    "manage.py",
}


def derive_python_roots(paths: Iterable[str]) -> tuple[str, ...]:
    """Find plausible sys.path roots in a monorepo.

    The repository root, directories with Python project markers, and parents of
    top-level packages (a directory containing ``__init__.py`` children but not
    itself being a package). This makes `from app.services import users` work
    when the package lives under ``apps/api/app``.
    """
    roots: set[str] = {""}
    package_dirs: set[str] = set()
    marker_dirs: set[str] = set()
    paths = tuple(paths)

    for path in paths:
        directory, _, name = path.rpartition("/")
        lowered = name.lower()
        if lowered == "__init__.py":
            package_dirs.add(directory)
        elif lowered in _PYTHON_ROOT_MARKERS:
            marker_dirs.add(directory)

    roots |= marker_dirs
    for package in package_dirs:
        parent = package.rpartition("/")[0]
        if parent not in package_dirs:
            roots.add(parent)

    if any(path.startswith("src/") for path in paths):
        roots.add("src")

    return tuple(sorted(roots, key=lambda root: (len(root), root)))


@dataclass(frozen=True, slots=True)
class Resolution:
    status: str  # resolved | unresolved | external | ambiguous
    target_path: str | None
    confidence: str  # verified | estimated
    method: str
    reason: str


def _unresolved(reason: str, method: str = "unknown") -> Resolution:
    return Resolution(status="unresolved", target_path=None, confidence="estimated", method=method, reason=reason)


def _external(reason: str) -> Resolution:
    return Resolution(
        status="external",
        target_path=None,
        confidence="verified",
        method="package_entry",
        reason=reason,
    )


def _ambiguous(reason: str) -> Resolution:
    return Resolution(status="ambiguous", target_path=None, confidence="estimated", method="unknown", reason=reason)


def _clean_rel(value: str) -> str | None:
    """Normalise a repository-relative path, rejecting escapes."""
    normalized = posixpath.normpath(value.replace("\\", "/"))
    if normalized in {"", "."}:
        return None
    if normalized == ".." or normalized.startswith("../") or normalized.startswith("/"):
        return None
    if normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


class ImportResolver:
    """Resolves import specifiers against a set of known repository paths.

    ``known_paths`` are canonical repository-relative POSIX paths: the files that
    make up the index. An import resolves only to one of them, so nothing outside
    the index is reachable, even if the file exists under ``root``. Order is kept
    from the input because the case-insensitive fallback depends on it.
    """

    def __init__(self, root: Path, known_paths: Iterable[str]) -> None:
        self.root = root
        self._known = tuple(dict.fromkeys(known_paths))
        self._known_set = frozenset(self._known)
        self._lower = {path.lower(): path for path in self._known}
        self._tsconfig_cache: dict[str, TsConfig | None] = {}
        self._python_roots = derive_python_roots(self._known)
        self._python_top_names = self._collect_python_top_names()

    # ------------------------------------------------------------------ public

    def resolve(
        self,
        importer_rel: str,
        module: str,
        language: str,
        imported_name: str | None = None,
    ) -> Resolution:
        if language == "python":
            return self._resolve_python(importer_rel, module, imported_name)
        return self._resolve_ecmascript(importer_rel, module)

    # ------------------------------------------------------------------- files

    def _existing(self, candidates: list[str]) -> list[str]:
        matches: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            value = _clean_rel(candidate)
            if value is None or value in seen:
                continue
            seen.add(value)
            actual = value if value in self._known_set else self._lower.get(value.lower())
            if actual is not None and actual not in matches:
                matches.append(actual)
        return matches

    def _resolve_tier(
        self,
        candidates: list[str],
        *,
        method: str,
        confidence: str,
    ) -> Resolution | None:
        """Resolve one preference tier: zero matches → None, many → ambiguous."""
        matches = self._existing(candidates)
        if not matches:
            return None
        if len(matches) > 1:
            return _ambiguous(
                "More than one repository file matches this import: " + ", ".join(matches[:5])
            )
        target = matches[0]
        return Resolution(
            status="resolved",
            target_path=target,
            confidence=confidence,
            method=method,
            reason=f"Resolved to {target}.",
        )

    # ------------------------------------------------------------ ecmascript

    def _tsconfig_for(self, importer_rel: str) -> TsConfig | None:
        """Nearest tsconfig/jsconfig to the importer, walking up to the root."""
        directory = posixpath.dirname(importer_rel)
        while True:
            if directory not in self._tsconfig_cache:
                config_dir = self.root / directory if directory else self.root
                self._tsconfig_cache[directory] = load_tsconfig(config_dir, self.root)
            config = self._tsconfig_cache[directory]
            if config is not None:
                return config
            if not directory:
                return None
            directory = posixpath.dirname(directory)

    def _resolve_ecmascript(self, importer_rel: str, module: str) -> Resolution:
        if module.startswith("node:"):
            return _external("Node.js built-in module.")
        if module.startswith("#"):
            return _unresolved("Package 'imports' specifier (#) cannot be resolved statically.")
        if module.startswith("."):
            base = posixpath.normpath(posixpath.join(posixpath.dirname(importer_rel), module))
            if base.startswith(".."):
                return _unresolved("Relative import escapes the repository root.")
            return self._resolve_esm_path(base)
        if module.startswith("/"):
            return _unresolved("Absolute import specifiers are not resolved.")

        tsconfig = self._tsconfig_for(importer_rel)
        if tsconfig is not None:
            for candidate in tsconfig.candidates(module):
                direct = self._resolve_tier(
                    self._esm_direct_candidates(candidate),
                    method="tsconfig_paths",
                    confidence="estimated",
                )
                if direct is not None and direct.status == "resolved":
                    return Resolution(
                        status="resolved",
                        target_path=direct.target_path,
                        confidence="estimated",
                        method="tsconfig_paths",
                        reason=f"Resolved via tsconfig paths to {direct.target_path}.",
                    )
                indexed = self._resolve_tier(
                    self._esm_index_candidates(candidate),
                    method="tsconfig_paths",
                    confidence="estimated",
                )
                if indexed is not None and indexed.status == "resolved":
                    return indexed

        if module.startswith("@/") or module.startswith("~/"):
            return _unresolved(
                "Path alias is not configured in tsconfig/jsconfig, so it cannot be resolved."
            )
        return _external("External package; not part of this repository.")

    def _resolve_esm_path(self, base: str) -> Resolution:
        direct = self._resolve_tier(
            self._esm_direct_candidates(base), method="relative", confidence="verified"
        )
        if direct is not None:
            return direct
        indexed = self._resolve_tier(
            self._esm_index_candidates(base), method="index_file", confidence="estimated"
        )
        if indexed is not None:
            return indexed
        return _unresolved(
            "No repository file matches this relative import "
            f"(tried {', '.join(JS_EXTENSIONS)} and index files)."
        )

    def _esm_direct_candidates(self, base: str) -> list[str]:
        base = base.replace("\\", "/")
        suffix = posixpath.splitext(base)[1].lower()
        if suffix in _JS_ESM_SUFFIXES:
            stem = base[: -len(suffix)]
            # TypeScript ESM convention: import "./x.js" may refer to x.ts/tsx.
            return [f"{stem}{ext}" for ext in (".ts", ".tsx", ".mts", ".cts")] + [base]
        if suffix:
            return [base]
        return [f"{base}{ext}" for ext in JS_EXTENSIONS]

    def _esm_index_candidates(self, base: str) -> list[str]:
        suffix = posixpath.splitext(base)[1].lower()
        if suffix:
            return []
        return [f"{base}/index{ext}" for ext in JS_EXTENSIONS]

    # --------------------------------------------------------------- python

    def _collect_python_top_names(self) -> set[str]:
        names: set[str] = set()
        for prefix in self._python_roots:
            start = f"{prefix}/" if prefix else ""
            for path in self._known:
                if not path.startswith(start) or not path.endswith((".py", ".pyi")):
                    continue
                remainder = path[len(start) :]
                first = remainder.split("/", 1)[0]
                if "/" in remainder:
                    names.add(first)
                elif first.endswith((".py", ".pyi")):
                    names.add(first.rsplit(".", 1)[0])
        return names

    def _resolve_python(
        self, importer_rel: str, module: str, imported_name: str | None
    ) -> Resolution:
        if module.startswith("."):
            return self._resolve_python_relative(importer_rel, module, imported_name)

        parts = [part for part in module.split(".") if part]
        if not parts:
            return _unresolved("Import does not name a module.")

        resolved = self._resolve_python_tiers(parts, imported_name, method="python_module")
        if resolved is not None:
            return resolved

        first = parts[0]
        if first in sys.stdlib_module_names:
            return _external(f"'{first}' is part of the Python standard library.")
        if first in self._python_top_names:
            return _unresolved(
                f"'{first}' looks like a local package, but no matching module file exists."
            )
        return _external(f"'{first}' is an external Python package.")

    def _resolve_python_relative(
        self, importer_rel: str, module: str, imported_name: str | None
    ) -> Resolution:
        dots = len(module) - len(module.lstrip("."))
        remainder = module[dots:]
        base = posixpath.dirname(importer_rel)
        for _ in range(max(0, dots - 1)):
            if not base:
                return _unresolved("Relative import escapes the repository root.")
            base = posixpath.dirname(base)

        parts = [part for part in remainder.split(".") if part]
        resolved = self._resolve_python_tiers(
            parts, imported_name, method="relative", base=base
        )
        if resolved is not None:
            return resolved
        return _unresolved("Relative Python import does not match any repository module.")

    def _resolve_python_tiers(
        self,
        parts: list[str],
        imported_name: str | None,
        *,
        method: str,
        base: str = "",
    ) -> Resolution | None:
        """Try submodule → module file → package __init__, preferring imports."""
        submodule_candidates: list[str] = []
        module_candidates: list[str] = []
        init_candidates: list[str] = []

        for prefix in self._python_roots:
            root_base = posixpath.join(base, prefix) if prefix else base
            module_base = posixpath.join(root_base, *parts) if root_base else "/".join(parts)
            if imported_name and imported_name != "*":
                child = f"{module_base}/{imported_name}"
                submodule_candidates.extend([f"{child}.py", f"{child}/__init__.py"])
            module_candidates.append(f"{module_base}.py")
            init_candidates.append(f"{module_base}/__init__.py")

        for tier in (submodule_candidates, module_candidates, init_candidates):
            resolved = self._resolve_tier(tier, method=method, confidence="verified")
            if resolved is not None:
                return resolved
        return None
