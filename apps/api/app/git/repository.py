"""Detect and validate a read-only Git worktree for a registered repository."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from app.git.errors import GitInspectionError, classify_git_failure
from app.git.models import GitContext
from app.git.runner import GitRunner
from app.services.repos import get_repository_row

_MAX_METADATA_BYTES = 65_536


def _normalized_path(raw: bytes, *, base: Path | None = None) -> Path:
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise GitInspectionError(
            "Git returned an unusable path.",
            code="git_returned_invalid_path",
            status_code=502,
        ) from exc
    if not text:
        raise GitInspectionError(
            "Git did not return a usable worktree or metadata path.",
            code="git_not_repository",
            status_code=422,
        )
    try:
        candidate = Path(text)
        if not candidate.is_absolute() and base is not None:
            candidate = base / candidate
        return candidate.resolve()
    except (OSError, ValueError) as exc:
        raise GitInspectionError(
            "Git returned an unusable path.",
            code="git_returned_invalid_path",
            status_code=502,
        ) from exc


def _same_path(left: Path, right: Path) -> bool:
    return os.path.normcase(str(left)) == os.path.normcase(str(right))


def _inside(root: Path, candidate: Path) -> bool:
    try:
        common = os.path.commonpath([str(root), str(candidate)])
    except ValueError:
        return False
    return os.path.normcase(common) == os.path.normcase(str(root))


def _require_inside(root: Path, candidate: Path, *, code: str) -> None:
    if not _inside(root, candidate):
        raise GitInspectionError(
            "Git metadata resolves outside the registered repository. "
            "Linked worktrees and external Git directories are not supported.",
            code=code,
            status_code=409,
        )


def _read_bounded(path: Path) -> str:
    try:
        if not path.is_file():
            return ""
        with path.open("rb") as handle:
            raw = handle.read(_MAX_METADATA_BYTES + 1)
    except OSError as exc:
        raise GitInspectionError(
            "Git metadata could not be inspected safely.",
            code="git_metadata_unreadable",
            status_code=502,
        ) from exc
    if len(raw) > _MAX_METADATA_BYTES:
        raise GitInspectionError(
            "Git metadata is larger than the safe inspection limit.",
            code="git_metadata_unsafe",
            status_code=409,
        )
    return raw.decode("utf-8", "replace")


def _reject_commondir(git_dir: Path) -> None:
    """Reject any common-directory redirection inside Git metadata.

    RepoAtlas supports only a self-contained exact-root Git directory. A
    ``commondir`` file is the metadata marker for linked worktrees and
    relocated object stores, so its presence is unsupported even when the
    target happens to resolve inside the registered root.
    """

    commondir = git_dir / "commondir"
    if commondir.exists() or commondir.is_symlink():
        raise GitInspectionError(
            "Git common-directory metadata is not supported. Linked worktrees "
            "and relocated common directories are unsupported.",
            code="git_external_gitdir_unsupported",
            status_code=409,
        )


def _validate_dot_git_file(root: Path) -> None:
    dot_git = root / ".git"
    if not dot_git.exists():
        raise GitInspectionError(
            "Git metadata is missing from the registered repository.",
            code="git_metadata_missing",
            status_code=422,
        )
    resolved = dot_git.resolve()
    _require_inside(root, resolved, code="git_metadata_outside")
    if not dot_git.is_file():
        _reject_commondir(resolved)
        return
    content = _read_bounded(dot_git).splitlines()
    if not content:
        raise GitInspectionError(
            "The .git file is empty or invalid.",
            code="git_metadata_invalid",
            status_code=422,
        )
    first = content[0].strip()
    prefix = "gitdir:"
    if not first.lower().startswith(prefix):
        raise GitInspectionError(
            "The .git file does not contain a valid gitdir target.",
            code="git_metadata_invalid",
            status_code=422,
        )
    target_text = first[len(prefix) :].strip()
    if not target_text:
        raise GitInspectionError(
            "The .git file does not contain a valid gitdir target.",
            code="git_metadata_invalid",
            status_code=422,
        )
    target = (root / target_text).resolve()
    _require_inside(root, target, code="git_metadata_outside")
    _reject_commondir(target)


def _validate_metadata_children(root: Path, git_dir: Path, common_dir: Path) -> None:
    relative_paths = (
        "objects",
        "objects/info",
        "objects/pack",
        "index",
        "HEAD",
        "config",
        "packed-refs",
        "refs",
        "logs",
        "hooks",
        "info",
        "modules",
    )
    seen: set[Path] = set()
    for directory in (git_dir, common_dir):
        for relative in relative_paths:
            path = directory / relative
            if path in seen or not path.exists():
                continue
            seen.add(path)
            _require_inside(root, path.resolve(), code="git_metadata_outside")


def _validate_alternates(root: Path, git_dir: Path) -> None:
    alternates = (git_dir / "objects" / "info" / "alternates").resolve()
    _require_inside(root, alternates, code="git_alternates_outside")
    if alternates.exists() and not alternates.is_file():
        raise GitInspectionError(
            "Git alternates metadata is invalid.",
            code="git_alternates_outside",
            status_code=409,
        )
    if not alternates.is_file():
        return
    text = _read_bounded(alternates)
    objects_dir = (git_dir / "objects").resolve()
    _require_inside(root, objects_dir, code="git_alternates_outside")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        candidate = Path(line)
        if not candidate.is_absolute():
            candidate = objects_dir / candidate
        try:
            normalized = Path(os.path.abspath(candidate))
        except (OSError, ValueError) as exc:
            raise GitInspectionError(
                "Git alternates metadata could not be resolved safely.",
                code="git_alternates_outside",
                status_code=409,
            ) from exc
        # Reject paths that are plainly outside the root before resolving them,
        # so a malicious UNC/network path is not touched by the OS resolver.
        if not _inside(root, normalized):
            raise GitInspectionError(
                "Git alternates must remain inside the registered repository.",
                code="git_alternates_outside",
                status_code=409,
            )
        try:
            resolved = normalized.resolve()
        except (OSError, ValueError) as exc:
            raise GitInspectionError(
                "Git alternates metadata could not be resolved safely.",
                code="git_alternates_outside",
                status_code=409,
            ) from exc
        _require_inside(root, resolved, code="git_alternates_outside")


def _metadata_output(
    runner: GitRunner, root: Path, args: list[str], *, base: Path | None = None
) -> Path:
    result = runner.run(root, args)
    if result.timed_out:
        raise GitInspectionError(
            "Git metadata validation timed out.",
            code="git_timeout",
            status_code=504,
        )
    if result.returncode != 0:
        raise classify_git_failure(result.stderr, result.returncode)
    return _normalized_path(result.stdout, base=base)


def _validate_git_metadata(root: Path, runner: GitRunner) -> None:
    _validate_dot_git_file(root)
    git_dir = _metadata_output(
        runner, root, ["rev-parse", "--absolute-git-dir"]
    )
    common_dir = _metadata_output(
        runner, root, ["rev-parse", "--git-common-dir"], base=root
    )
    _require_inside(root, git_dir, code="git_external_gitdir_unsupported")
    _require_inside(root, common_dir, code="git_external_gitdir_unsupported")
    _reject_commondir(git_dir)
    _reject_commondir(common_dir)
    if not _same_path(git_dir, common_dir):
        raise GitInspectionError(
            "Git common-directory metadata is not supported. Linked worktrees "
            "and relocated common directories are unsupported.",
            code="git_external_gitdir_unsupported",
            status_code=409,
        )
    _validate_metadata_children(root, git_dir, common_dir)
    _validate_alternates(root, git_dir)
    _validate_alternates(root, common_dir)


def validate_repository_metadata(context: GitContext, runner: GitRunner) -> None:
    """Re-check metadata isolation before a Git command reads repository objects.

    ``inspect_repository`` validates once per request, but Git commands are
    separate subprocesses. Re-running the containment checks immediately before
    object-reading commands narrows the local concurrent-mutation window.
    """

    _validate_git_metadata(context.root, runner)


def inspect_repository(
    connection: sqlite3.Connection, repo_id: int, runner: GitRunner
) -> GitContext:
    row = get_repository_row(connection, repo_id)
    root = Path(str(row["root_path"])).resolve()
    if not root.is_dir():
        raise GitInspectionError(
            "The registered repository directory is unavailable.",
            code="git_worktree_required",
            status_code=422,
        )
    if not runner.available:
        raise GitInspectionError(
            "Git is not available on this machine.",
            code="git_not_available",
            status_code=503,
        )

    # Reject filesystem-level metadata redirection before any Git command runs.
    # This catches a ``commondir`` marker even when Git itself would fail with a
    # generic "not a repository" error.
    if (root / ".git").exists():
        _validate_dot_git_file(root)

    inside = runner.run(root, ["rev-parse", "--is-inside-work-tree"])
    if inside.timed_out:
        raise GitInspectionError(
            "Git repository detection timed out.",
            code="git_timeout",
            status_code=504,
        )
    if inside.returncode != 0:
        raise classify_git_failure(inside.stderr, inside.returncode)
    if inside.stdout.strip().lower() != b"true":
        raise GitInspectionError(
            "The path is a Git repository but not a usable worktree.",
            code="git_worktree_required",
            status_code=422,
        )

    top = runner.run(root, ["rev-parse", "--show-toplevel"])
    if top.timed_out:
        raise GitInspectionError(
            "Git worktree detection timed out.",
            code="git_timeout",
            status_code=504,
        )
    if top.returncode != 0:
        raise classify_git_failure(top.stderr, top.returncode)
    git_root = _normalized_path(top.stdout)

    if _same_path(root, git_root):
        _validate_git_metadata(root, runner)
        return GitContext(
            repo_id=repo_id,
            root=root,
            git_root=git_root,
            root_mode="exact",
            index_generation=int(row["index_generation"]),
        )

    if not _inside(git_root, root):
        raise GitInspectionError(
            "Git's worktree root is outside the registered repository.",
            code="git_root_outside_repository",
            status_code=409,
        )

    return GitContext(
        repo_id=repo_id,
        root=root,
        git_root=git_root,
        root_mode="nested",
        index_generation=int(row["index_generation"]),
    )


def require_exact_repository(context: GitContext) -> GitContext:
    if context.root_mode != "exact":
        raise GitInspectionError(
            "The registered directory is inside a larger Git worktree. "
            "Only exact-root Git repositories are supported in this phase.",
            code="git_nested_root_unsupported",
            status_code=409,
            details={"root_mode": context.root_mode},
        )
    return context
