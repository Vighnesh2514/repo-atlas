"""Deterministic file change classification for incremental indexing.

This module only plans. It compares the content hashes recorded by the last
index run with the files observed on disk now. It never writes to the
database and does not change how scans run today.

Classification rules:

* The content hash is the only equality signal. Size and mtime are never used,
  so same-size edits and edits with a restored mtime are detected, while a
  touched but otherwise identical file is unchanged.
* A previous record with no hash (NULL, for files that were skipped, unsupported
  or unreadable at the last index) proves nothing about its prior content. If
  the path still exists, it is classified as modified so it is reprocessed.
* A path whose hash could not be computed is unreadable. It is neither new,
  modified, unchanged nor deleted: the file still exists, so its previous
  record must be kept rather than removed.
* Renames are paired only when the same hash appears exactly once among the
  deleted paths and exactly once among the new paths, and no retained
  (unchanged) file has that hash. Every other case is reported as a delete
  plus a new file, and the hash is listed in ``ambiguous_hashes``. Renames
  that also edit the content cannot be matched and appear as delete plus new.
* Outputs are sorted by path, so results do not depend on input order.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_HASH_CHUNK_BYTES = 1 << 20


@dataclass(frozen=True, slots=True)
class IndexedFile:
    """A file as recorded by the previous index run."""

    rel_path: str
    content_hash: str | None


@dataclass(frozen=True, slots=True)
class ObservedFile:
    """A file as found on disk now. ``content_hash`` is None if it was unreadable."""

    rel_path: str
    content_hash: str | None


@dataclass(frozen=True, slots=True)
class RenamedFile:
    old_rel_path: str
    new_rel_path: str
    content_hash: str


@dataclass(frozen=True, slots=True)
class ChangePlan:
    new: tuple[str, ...] = ()
    modified: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()
    deleted: tuple[str, ...] = ()
    renamed: tuple[RenamedFile, ...] = ()
    unreadable: tuple[str, ...] = ()
    ambiguous_hashes: tuple[str, ...] = ()


def hash_file(path: Path) -> str:
    """SHA-256 of the raw bytes, streamed. Matches ``chunks.hash_source``."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def observe_file(rel_path: str, path: Path) -> ObservedFile:
    """Hash a file on disk, recording it as unreadable instead of raising."""
    try:
        return ObservedFile(rel_path=rel_path, content_hash=hash_file(path))
    except OSError:
        return ObservedFile(rel_path=rel_path, content_hash=None)


def plan_changes(
    previous: Iterable[IndexedFile],
    observed: Iterable[ObservedFile],
) -> ChangePlan:
    previous_by_path = _index_by_path(previous, "previous")
    observed_by_path = _index_by_path(observed, "observed")

    new: list[str] = []
    modified: list[str] = []
    unchanged: list[str] = []
    unreadable: list[str] = []

    for path in sorted(observed_by_path):
        content_hash = observed_by_path[path].content_hash
        if content_hash is None:
            unreadable.append(path)
            continue
        prior = previous_by_path.get(path)
        if prior is None:
            new.append(path)
        elif prior.content_hash is None or prior.content_hash != content_hash:
            modified.append(path)
        else:
            unchanged.append(path)

    deleted = sorted(path for path in previous_by_path if path not in observed_by_path)

    renamed, ambiguous_hashes, paired_old, paired_new = _pair_renames(
        previous_by_path, observed_by_path, deleted, new, unchanged
    )

    return ChangePlan(
        new=tuple(path for path in new if path not in paired_new),
        modified=tuple(modified),
        unchanged=tuple(unchanged),
        deleted=tuple(path for path in deleted if path not in paired_old),
        renamed=tuple(sorted(renamed, key=lambda item: item.old_rel_path)),
        unreadable=tuple(unreadable),
        ambiguous_hashes=tuple(ambiguous_hashes),
    )


def _pair_renames(
    previous_by_path: dict[str, IndexedFile],
    observed_by_path: dict[str, ObservedFile],
    deleted: list[str],
    new: list[str],
    unchanged: list[str],
) -> tuple[list[RenamedFile], list[str], set[str], set[str]]:
    retained_hashes = {previous_by_path[path].content_hash for path in unchanged}

    deleted_by_hash: dict[str, list[str]] = defaultdict(list)
    for path in deleted:
        content_hash = previous_by_path[path].content_hash
        if content_hash is not None:
            deleted_by_hash[content_hash].append(path)

    new_by_hash: dict[str, list[str]] = defaultdict(list)
    for path in new:
        content_hash = observed_by_path[path].content_hash
        if content_hash is not None:
            new_by_hash[content_hash].append(path)

    renamed: list[RenamedFile] = []
    ambiguous: list[str] = []
    paired_old: set[str] = set()
    paired_new: set[str] = set()

    for content_hash in sorted(set(deleted_by_hash) & set(new_by_hash)):
        old_paths = deleted_by_hash[content_hash]
        new_paths = new_by_hash[content_hash]
        if content_hash in retained_hashes or len(old_paths) != 1 or len(new_paths) != 1:
            ambiguous.append(content_hash)
            continue
        renamed.append(RenamedFile(old_paths[0], new_paths[0], content_hash))
        paired_old.add(old_paths[0])
        paired_new.add(new_paths[0])

    return renamed, ambiguous, paired_old, paired_new


def _index_by_path(items: Iterable, label: str) -> dict:
    by_path: dict = {}
    for item in items:
        if item.rel_path in by_path:
            raise ValueError(f"Duplicate {label} path: {item.rel_path}")
        by_path[item.rel_path] = item
    return by_path
