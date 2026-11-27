"""Bounded, read-only Git commit history."""

from __future__ import annotations

import sqlite3

from app.core.config import Settings
from app.git.errors import GitInspectionError
from app.git.models import CommitInfo, GitContext
from app.git.paths import normalize_git_path
from app.git.repository import require_exact_repository, validate_repository_metadata
from app.git.runner import GitRunner


def _resolve_commit(runner: GitRunner, context: GitContext, ref: str) -> str:
    result = runner.run(
        context.root,
        ["rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
    )
    if result.timed_out:
        raise GitInspectionError(
            "Git revision resolution timed out.",
            code="git_timeout",
            status_code=504,
        )
    if result.returncode != 0:
        raise GitInspectionError(
            "The requested Git revision is not a commit.",
            code="git_invalid_reference",
            status_code=400,
        )
    value = result.stdout.decode("utf-8", "replace").strip()
    if len(value) < 7:
        raise GitInspectionError(
            "Git returned an invalid commit identifier.",
            code="git_invalid_reference",
            status_code=400,
        )
    return value


def _commit_files(
    runner: GitRunner, context: GitContext, commit: str, limit: int
) -> tuple[tuple[str, ...], int, bool, list[str]]:
    result = runner.run(
        context.root,
        [
            "diff-tree",
            "--no-commit-id",
            "--name-only",
            "--root",
            "-r",
            "-z",
            "--find-renames",
            commit,
        ],
        max_stdout=256_000,
    )
    if result.timed_out:
        return (), 0, False, ["Commit file list timed out."]
    if result.returncode != 0 and not result.truncated:
        return (), 0, False, ["Commit file list was unavailable."]
    paths: list[str] = []
    warnings: list[str] = []
    if result.truncated:
        warnings.append("Commit file list was truncated by the server limit.")
    for raw in result.stdout.split(b"\0"):
        if not raw:
            continue
        try:
            text = raw.decode("utf-8")
            rel = normalize_git_path(text)
        except Exception:
            warnings.append("A commit path was invalid or not UTF-8 and was skipped.")
            continue
        paths.append(rel)
    total = len(paths)
    return tuple(paths[:limit]), total, total > limit or result.truncated, warnings


def commits_payload(
    connection: sqlite3.Connection,
    context: GitContext,
    runner: GitRunner,
    settings: Settings,
    *,
    limit: int,
    before: str | None,
    path: str | None,
) -> dict[str, object]:
    require_exact_repository(context)
    validate_repository_metadata(context, runner)
    limit = min(max(1, limit), settings.git_max_commits)

    head = runner.run(context.root, ["rev-parse", "--verify", "HEAD"])
    if head.timed_out:
        raise GitInspectionError(
            "Git history lookup timed out.",
            code="git_timeout",
            status_code=504,
        )
    if head.returncode != 0:
        return {
            "repo_id": context.repo_id,
            "commits": [],
            "returned": 0,
            "limit": limit,
            "has_more": False,
            "empty_repo": True,
            "warnings": ["The repository has no commits yet."],
        }

    args = [
        "log",
        f"--max-count={limit + 1}",
        "--format=%H%x00%h%x00%an%x00%ae%x00%aI%x00%s%x00%P",
    ]
    if before:
        resolved = _resolve_commit(runner, context, before)
        args.extend(["--skip=1", resolved])
    else:
        args.append("HEAD")
    if path:
        rel = normalize_git_path(path)
        args.extend(["--", rel])

    validate_repository_metadata(context, runner)
    result = runner.run(context.root, args, max_stdout=settings.git_max_output_bytes)
    warnings: list[str] = []
    if result.timed_out:
        raise GitInspectionError(
            "Git history lookup timed out.",
            code="git_timeout",
            status_code=504,
        )
    if result.returncode != 0 and not result.truncated:
        raise GitInspectionError(
            "Git history could not be read.",
            code="git_command_failed",
            status_code=502,
        )
    if result.truncated:
        warnings.append("Git history output was truncated by the server limit.")

    records: list[CommitInfo] = []
    for raw_line in result.stdout.splitlines():
        if not raw_line:
            continue
        fields = raw_line.split(b"\0")
        if len(fields) < 7:
            warnings.append("A malformed Git history record was skipped.")
            continue
        hash_value, short, author, _email, timestamp, subject, parents = fields[:7]
        parents_value = tuple(
            item.decode("ascii", "replace")
            for item in parents.split()
            if item
        )
        try:
            commit = CommitInfo(
                hash=hash_value.decode("ascii"),
                short_hash=short.decode("utf-8", "replace"),
                author_name=author.decode("utf-8", "replace"),
                author_email="",
                committed_at=timestamp.decode("utf-8", "replace"),
                subject=subject.decode("utf-8", "replace"),
                parents=parents_value,
            )
        except (UnicodeDecodeError, ValueError):
            warnings.append("A malformed Git history record was skipped.")
            continue
        records.append(commit)

    has_more = len(records) > limit
    records = records[:limit]
    validate_repository_metadata(context, runner)
    enriched: list[CommitInfo] = []
    for commit in records:
        files, total, files_truncated, file_warnings = _commit_files(
            runner, context, commit.hash, 50
        )
        warnings.extend(file_warnings)
        enriched.append(
            CommitInfo(
                hash=commit.hash,
                short_hash=commit.short_hash,
                author_name=commit.author_name,
                author_email="",
                committed_at=commit.committed_at,
                subject=commit.subject,
                parents=commit.parents,
                changed_files=files,
                file_count=total,
                files_truncated=files_truncated,
                warnings=tuple(file_warnings),
            )
        )

    return {
        "repo_id": context.repo_id,
        "commits": [
            {
                "hash": commit.hash,
                "short_hash": commit.short_hash,
                "author": commit.author_name,
                "committed_at": commit.committed_at,
                "subject": commit.subject,
                "parents": list(commit.parents),
                "changed_files": list(commit.changed_files),
                "file_count": commit.file_count,
                "files_truncated": commit.files_truncated,
                "warnings": list(commit.warnings),
            }
            for commit in enriched
        ],
        "returned": len(enriched),
        "limit": limit,
        "has_more": has_more,
        "empty_repo": False,
        "warnings": list(dict.fromkeys(warnings)),
    }
