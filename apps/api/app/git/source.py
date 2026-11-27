"""Bounded read of a file from a Git revision for symbol comparison.

The bytes are parsed in memory and are never returned by an API endpoint.
Only the fixed ``HEAD`` revision is supported, paths are repository-relative,
and the existing metadata isolation is revalidated before the read.
"""

from __future__ import annotations

from pathlib import Path

from app.core.paths import resolve_within_root
from app.git.errors import GitInspectionError
from app.git.models import GitContext
from app.git.paths import normalize_git_path
from app.git.repository import validate_repository_metadata
from app.git.runner import GitRunner

_MISSING_MARKERS = (
    b"does not exist in",
    b"exists on disk, but not in",
    b"unknown revision",
    b"invalid object name",
    b"not a valid object name",
)


def read_revision_source(
    runner: GitRunner,
    context: GitContext,
    *,
    path: str,
    max_bytes: int,
) -> tuple[bytes | None, str | None]:
    """Return ``(source, reason)`` for a file at ``HEAD``.

    ``source`` is ``None`` when the file is absent from the base revision, is
    too large, or exceeds the bounded read. The caller decides whether that
    makes symbol comparison partial or unavailable.
    """

    validate_repository_metadata(context, runner)
    rel_path = normalize_git_path(path)
    result = runner.run(
        context.root,
        ["show", "--no-textconv", "--no-color", f"HEAD:{rel_path}"],
        max_stdout=max(4096, max_bytes),
    )
    if result.timed_out:
        raise GitInspectionError(
            "Reading the Git base version timed out.",
            code="git_timeout",
            status_code=504,
        )
    if result.truncated:
        return None, "The Git base version exceeds the analysis byte limit."
    if result.returncode != 0:
        lowered = result.stderr or b""
        if any(marker in lowered for marker in _MISSING_MARKERS):
            return None, "The file does not exist in the Git base revision."
        raise GitInspectionError(
            "The Git base version could not be read.",
            code="git_command_failed",
            status_code=502,
        )
    return result.stdout, None


def read_working_source(
    root: Path,
    path: str,
    *,
    max_bytes: int,
) -> tuple[bytes | None, str | None]:
    """Read a repository-relative working-tree file with a byte ceiling."""

    try:
        target = resolve_within_root(root, tuple(path.split("/")))
    except Exception:
        return None, "The working-tree path is not contained by the repository."
    try:
        if not target.is_file():
            return None, "The file is no longer present in the working tree."
        size = target.stat().st_size
        if size > max_bytes:
            return None, "The working-tree file exceeds the analysis byte limit."
        with target.open("rb") as handle:
            source = handle.read(max_bytes + 1)
    except OSError:
        return None, "The working-tree file could not be read."
    if len(source) > max_bytes:
        return None, "The working-tree file exceeds the analysis byte limit."
    return source, None
