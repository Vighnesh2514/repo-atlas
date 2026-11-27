"""Normalized Git inspection errors.

Git stderr is intentionally discarded here. Callers receive a stable code and
message, never raw command output, credentials or filesystem internals.
"""

from __future__ import annotations

from app.core.errors import AppError


class GitInspectionError(AppError):
    """A safe Git inspection failure using the application error envelope."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        status_code: int,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code, details=details)


def classify_git_failure(stderr: bytes, returncode: int) -> GitInspectionError:
    text = stderr.decode("utf-8", "replace").casefold()
    if "dubious ownership" in text:
        return GitInspectionError(
            "Git rejected this repository because of file ownership. "
            "Run RepoAtlas as the repository owner or configure Git explicitly.",
            code="git_ownership_rejected",
            status_code=409,
        )
    if "not a git repository" in text or "not a git work tree" in text:
        return GitInspectionError(
            "This directory is not a usable Git worktree.",
            code="git_not_repository",
            status_code=422,
        )
    if "not a valid object name" in text or "unknown revision" in text:
        return GitInspectionError(
            "The Git revision is not valid.",
            code="git_invalid_reference",
            status_code=400,
        )
    if returncode == 128:
        return GitInspectionError(
            "Git could not inspect this repository.",
            code="git_command_failed",
            status_code=502,
        )
    return GitInspectionError(
        "Git inspection failed.",
        code="git_command_failed",
        status_code=502,
    )
