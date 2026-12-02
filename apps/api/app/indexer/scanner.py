"""Safe, streaming filesystem scanner.

Design constraints (Phase 2 brief):

* Never recurse into excluded, secret or linked directories.
* Never read a whole file; only a small head is read to classify unknown types.
* Never crash on an unreadable directory or file — count it and continue.
* Stream results so a large repository is never held in memory.
* Cap depth, file count and per-file size.
"""

from __future__ import annotations

import logging
import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from app.indexer.filters import (
    is_excluded_dir,
    is_excluded_file,
    is_known_binary,
    is_known_text,
    language_for,
    looks_binary,
)

logger = logging.getLogger(__name__)

FILE_BATCH_SIZE = 200
_SNIFF_BYTES = 8192


@dataclass(slots=True)
class ScanLimits:
    max_files: int = 50_000
    max_depth: int = 32
    max_file_bytes: int = 1_048_576
    extra_excluded_dirs: tuple[str, ...] = ()


@dataclass(slots=True)
class ScannedDirectory:
    rel_path: str
    parent_path: str
    name: str
    depth: int


@dataclass(slots=True)
class ScannedFile:
    rel_path: str
    dir_path: str
    name: str
    ext: str
    language: str | None
    size_bytes: int
    mtime_ns: int
    parse_status: str
    skip_reason: str | None


@dataclass(slots=True)
class ScanStats:
    directories_seen: int = 0
    files_seen: int = 0
    files_indexed: int = 0
    supported_files: int = 0
    skipped_files: int = 0
    skipped_directories: int = 0
    total_bytes: int = 0
    truncated: bool = False
    unreadable_paths: list[str] = field(default_factory=list)


ScanEvent = tuple[str, object]


def _scandir(path: Path) -> os.ScandirIterator[str]:
    """Indirection so tests can simulate permission failures."""
    return os.scandir(path)


def _is_link(entry: os.DirEntry[str]) -> bool:
    """True for symlinks and Windows junctions (both are never followed)."""
    if entry.is_symlink():
        return True
    is_junction = getattr(entry, "is_junction", None)
    return bool(callable(is_junction) and is_junction())


def _sniff_binary(path: str) -> bool:
    with open(path, "rb") as handle:
        head = handle.read(_SNIFF_BYTES)
    return looks_binary(head)


def _join(parent: str, name: str) -> str:
    return f"{parent}/{name}" if parent else name


def iter_scan(root: Path, limits: ScanLimits, stats: ScanStats) -> Iterator[ScanEvent]:
    """Yield ``("directory", ScannedDirectory)`` and ``("files", list[ScannedFile])``."""
    root = Path(root)
    root_name = root.name or root.drive.rstrip("\\/:") or "repository"

    yield "directory", ScannedDirectory(
        rel_path="", parent_path="", name=root_name, depth=0
    )

    stack: list[tuple[str, Path, int]] = [("", root, 0)]
    batch: list[ScannedFile] = []

    while stack:
        rel_dir, abs_dir, depth = stack.pop()
        stats.directories_seen += 1

        if depth >= limits.max_depth:
            stats.skipped_directories += 1
            logger.debug(
                "scan_depth_limit",
                extra={"event": "scan_depth_limit", "path": rel_dir, "depth": depth},
            )
            continue

        try:
            with _scandir(abs_dir) as iterator:
                entries = sorted(iterator, key=lambda item: item.name.lower())
        except PermissionError:
            stats.skipped_directories += 1
            stats.unreadable_paths.append(rel_dir)
            logger.warning(
                "scan_permission_denied",
                extra={"event": "scan_permission_denied", "path": rel_dir},
            )
            continue
        except OSError:
            stats.skipped_directories += 1
            stats.unreadable_paths.append(rel_dir)
            logger.warning(
                "scan_directory_unreadable",
                extra={"event": "scan_directory_unreadable", "path": rel_dir},
            )
            continue

        child_dirs: list[tuple[str, Path, int]] = []

        for entry in entries:
            if stats.truncated:
                break

            try:
                is_directory = entry.is_dir(follow_symlinks=False)
            except OSError:
                stats.skipped_files += 1
                stats.unreadable_paths.append(_join(rel_dir, entry.name))
                continue

            try:
                is_link = _is_link(entry)
            except OSError:
                if is_directory:
                    stats.skipped_directories += 1
                else:
                    stats.skipped_files += 1
                stats.unreadable_paths.append(_join(rel_dir, entry.name))
                continue

            if is_link:
                if is_directory:
                    stats.skipped_directories += 1
                else:
                    stats.skipped_files += 1
                continue

            if is_directory:
                if is_excluded_dir(entry.name, limits.extra_excluded_dirs):
                    stats.skipped_directories += 1
                    continue

                child_rel = _join(rel_dir, entry.name)
                yield "directory", ScannedDirectory(
                    rel_path=child_rel,
                    parent_path=rel_dir,
                    name=entry.name,
                    depth=depth + 1,
                )
                child_dirs.append((child_rel, Path(entry.path), depth + 1))
                continue

            stats.files_seen += 1

            if not entry.is_file(follow_symlinks=False):
                stats.skipped_files += 1
                continue

            name = entry.name
            if is_excluded_file(name):
                stats.skipped_files += 1
                continue

            try:
                file_stat = entry.stat(follow_symlinks=False)
            except OSError:
                stats.skipped_files += 1
                stats.unreadable_paths.append(_join(rel_dir, name))
                continue

            if not stat.S_ISREG(file_stat.st_mode):
                stats.skipped_files += 1
                continue

            if is_known_binary(name):
                stats.skipped_files += 1
                continue

            if not is_known_text(name):
                try:
                    sniffed_binary = _sniff_binary(entry.path)
                except OSError:
                    stats.skipped_files += 1
                    stats.unreadable_paths.append(_join(rel_dir, name))
                    continue
                if sniffed_binary:
                    stats.skipped_files += 1
                    continue

            language = language_for(name)
            too_large = file_stat.st_size > limits.max_file_bytes

            if too_large:
                skip_reason = "too_large"
            elif language is None:
                skip_reason = "unsupported"
            else:
                skip_reason = None

            batch.append(
                ScannedFile(
                    rel_path=_join(rel_dir, name),
                    dir_path=rel_dir,
                    name=name,
                    ext=Path(name).suffix.lower(),
                    language=language,
                    size_bytes=file_stat.st_size,
                    mtime_ns=file_stat.st_mtime_ns,
                    parse_status="pending" if language and not too_large else "skipped",
                    skip_reason=skip_reason,
                )
            )

            stats.files_indexed += 1
            stats.total_bytes += file_stat.st_size
            if language is not None:
                stats.supported_files += 1

            if stats.files_indexed >= limits.max_files:
                stats.truncated = True
                logger.warning(
                    "scan_file_limit_reached",
                    extra={"event": "scan_file_limit_reached", "limit": limits.max_files},
                )
                break

            if len(batch) >= FILE_BATCH_SIZE:
                yield "files", batch
                batch = []

        # Depth-first, alphabetical: push in reverse so the first child pops first.
        for child in reversed(child_dirs):
            stack.append(child)

    if batch:
        yield "files", batch
