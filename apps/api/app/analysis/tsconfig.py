"""Tolerant tsconfig/jsconfig reader for path aliases.

TypeScript configs are JSONC (comments, trailing commas), so the standard json
module is not enough. Only ``compilerOptions.baseUrl`` and ``paths`` are used.
"""

from __future__ import annotations

import json
import logging
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_MAX_CONFIG_BYTES = 512 * 1024
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")


def strip_jsonc(text: str) -> str:
    out: list[str] = []
    index = 0
    length = len(text)
    in_string = False
    escaped = False

    while index < length:
        char = text[index]
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue

        if char == '"':
            in_string = True
            out.append(char)
            index += 1
            continue

        if char == "/" and index + 1 < length and text[index + 1] == "/":
            index += 2
            while index < length and text[index] not in "\r\n":
                index += 1
            continue

        if char == "/" and index + 1 < length and text[index + 1] == "*":
            index += 2
            while index + 1 < length and not (text[index] == "*" and text[index + 1] == "/"):
                index += 1
            index += 2
            continue

        out.append(char)
        index += 1

    return _TRAILING_COMMA.sub(r"\1", "".join(out))


@dataclass(frozen=True, slots=True)
class TsConfig:
    base_dir: str
    paths: tuple[tuple[str, tuple[str, ...]], ...]

    def candidates(self, specifier: str) -> list[str]:
        results: list[str] = []
        for pattern, targets in self.paths:
            star = None
            if "*" in pattern:
                prefix, suffix = pattern.split("*", 1)
                if not specifier.startswith(prefix) or not specifier.endswith(suffix):
                    continue
                end = len(specifier) - len(suffix) if suffix else len(specifier)
                star = specifier[len(prefix) : end]
            elif pattern != specifier:
                continue

            for target in targets:
                value = target.replace("*", star) if star is not None else target
                results.append(_join(self.base_dir, value))

        results.append(_join(self.base_dir, specifier))
        return results


def _join(base: str, value: str) -> str:
    value = value.replace("\\", "/")
    combined = (
        posixpath.normpath(posixpath.join(base, value)) if base else posixpath.normpath(value)
    )
    if combined in {".", ""}:
        return ""
    if combined.startswith("./"):
        combined = combined[2:]
    return combined


def load_tsconfig(config_dir: Path, repo_root: Path) -> TsConfig | None:
    for name in ("tsconfig.json", "jsconfig.json"):
        path = config_dir / name
        if not path.is_file():
            continue
        try:
            if path.stat().st_size > _MAX_CONFIG_BYTES:
                logger.warning(
                    "tsconfig_too_large", extra={"event": "tsconfig_too_large", "name": name}
                )
                return None
            raw = path.read_text(encoding="utf-8", errors="replace")
            data = json.loads(strip_jsonc(raw))
        except (OSError, ValueError) as exc:
            logger.warning(
                "tsconfig_unreadable",
                extra={"event": "tsconfig_unreadable", "name": name, "error": str(exc)},
            )
            return None

        try:
            relative_dir = config_dir.relative_to(repo_root).as_posix()
        except ValueError:
            relative_dir = ""
        if relative_dir == ".":
            relative_dir = ""

        options = data.get("compilerOptions") if isinstance(data, dict) else None
        if not isinstance(options, dict):
            return TsConfig(base_dir=relative_dir, paths=())

        base_dir = relative_dir
        if isinstance(options.get("baseUrl"), str):
            base_dir = _join(relative_dir, options["baseUrl"])

        paths: list[tuple[str, tuple[str, ...]]] = []
        raw_paths = options.get("paths")
        if isinstance(raw_paths, dict):
            for key, value in raw_paths.items():
                if isinstance(key, str) and isinstance(value, list):
                    targets = tuple(item for item in value if isinstance(item, str))
                    if targets:
                        paths.append((key, targets))

        return TsConfig(base_dir=base_dir, paths=tuple(paths))

    return None
