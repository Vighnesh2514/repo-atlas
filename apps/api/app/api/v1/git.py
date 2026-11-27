"""Read-only Git status, changes, diff and history endpoints."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.git.changes import changes_payload, status_payload
from app.git.diff import file_diff_payload, read_file_diff
from app.git.errors import GitInspectionError
from app.git.history import commits_payload
from app.git.repository import inspect_repository, require_exact_repository
from app.git.runner import GitRunner
from app.db.session import get_db
from app.services.repos import get_repository_row

router = APIRouter(prefix="/repos", tags=["git"])

ChangeScope = Literal["all", "staged", "unstaged", "untracked"]
DiffScope = Literal["staged", "unstaged", "working", "untracked"]


class GitStatusResponse(BaseModel):
    repo_id: int
    available: bool
    is_git: bool
    root_mode: str
    error_code: str | None = None
    error_message: str | None = None
    branch: str | None
    head: str | None
    head_short: str | None
    detached: bool
    empty_repo: bool
    dirty: bool
    staged_count: int
    unstaged_count: int
    untracked_count: int
    conflicted_count: int
    limitations: list[str]
    git: dict[str, object]


class GitChangeResponse(BaseModel):
    path: str
    old_path: str | None
    change_type: str
    staged_status: str | None
    unstaged_status: str | None
    staged: bool
    unstaged: bool
    untracked: bool
    binary: bool
    additions: int | None
    deletions: int | None
    index_state: str
    index_generation: int | None
    warnings: list[str]


class GitChangesResponse(BaseModel):
    repo_id: int
    scope: str
    page: int
    page_size: int
    total: int
    has_more: bool
    changes: list[GitChangeResponse]
    git: dict[str, object]
    limitations: list[str]


class GitDiffLineResponse(BaseModel):
    kind: Literal["added", "removed", "context"]
    old_line: int | None
    new_line: int | None
    content: str


class GitDiffHunkResponse(BaseModel):
    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    lines: list[GitDiffLineResponse]


class GitFileDiffResponse(BaseModel):
    path: str
    old_path: str | None
    change_type: str
    scope: str
    old_mode: str | None
    new_mode: str | None
    binary: bool
    truncated: bool
    additions: int
    deletions: int
    hunks: list[GitDiffHunkResponse]
    warnings: list[str]


class GitCommitResponse(BaseModel):
    hash: str
    short_hash: str
    author: str
    committed_at: str
    subject: str
    parents: list[str]
    changed_files: list[str]
    file_count: int
    files_truncated: bool
    warnings: list[str]


class GitCommitsResponse(BaseModel):
    repo_id: int
    commits: list[GitCommitResponse]
    returned: int
    limit: int
    has_more: bool
    empty_repo: bool
    warnings: list[str]


def _runner(request: Request) -> GitRunner:
    return GitRunner(request.app.state.settings)


def _unavailable_status(
    repo_id: int, *, is_git: bool, error: GitInspectionError | None = None
) -> dict[str, object]:
    return {
        "repo_id": repo_id,
        "available": False,
        "is_git": is_git,
        "root_mode": "unknown",
        "error_code": error.code if error is not None else None,
        "error_message": error.message if error is not None else None,
        "branch": None,
        "head": None,
        "head_short": None,
        "detached": False,
        "empty_repo": False,
        "dirty": False,
        "staged_count": 0,
        "unstaged_count": 0,
        "untracked_count": 0,
        "conflicted_count": 0,
        "limitations": (
            [error.message]
            if error is not None
            else ["Git inspection is unavailable for this repository."]
        ),
        "git": {},
    }


@router.get(
    "/{repo_id}/git/status",
    response_model=GitStatusResponse,
    summary="Read-only Git repository status",
)
def get_git_status(
    repo_id: int,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    row = get_repository_row(connection, repo_id)
    runner = _runner(request)
    try:
        context = inspect_repository(connection, repo_id, runner)
        return status_payload(connection, context, runner)
    except GitInspectionError as error:
        return _unavailable_status(
            repo_id, is_git=bool(row["is_git"]), error=error
        )


@router.get(
    "/{repo_id}/git/changes",
    response_model=GitChangesResponse,
    summary="Bounded changed-file list",
)
def get_git_changes(
    repo_id: int,
    request: Request,
    scope: ChangeScope = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    row = get_repository_row(connection, repo_id)
    runner = _runner(request)
    context = require_exact_repository(inspect_repository(connection, repo_id, runner))
    return changes_payload(
        connection,
        context,
        runner,
        request.app.state.settings,
        scope=scope,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{repo_id}/git/diff",
    response_model=GitFileDiffResponse,
    summary="Bounded unified diff for one changed file",
)
def get_git_diff(
    repo_id: int,
    request: Request,
    path: str = Query(min_length=1, max_length=4096),
    scope: DiffScope = Query(default="working"),
    context: int = Query(default=3, ge=0, le=10),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    get_repository_row(connection, repo_id)
    runner = _runner(request)
    git_context = require_exact_repository(
        inspect_repository(connection, repo_id, runner)
    )
    diff = read_file_diff(
        connection,
        git_context,
        runner,
        request.app.state.settings,
        path=path,
        scope=scope,
        context_lines=context,
    )
    return file_diff_payload(diff)


@router.get(
    "/{repo_id}/git/commits",
    response_model=GitCommitsResponse,
    summary="Bounded recent Git commits",
)
def get_git_commits(
    repo_id: int,
    request: Request,
    limit: int = Query(default=25, ge=1, le=200),
    before: str | None = Query(default=None, max_length=200),
    path: str | None = Query(default=None, max_length=4096),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    get_repository_row(connection, repo_id)
    runner = _runner(request)
    git_context = require_exact_repository(
        inspect_repository(connection, repo_id, runner)
    )
    return commits_payload(
        connection,
        git_context,
        runner,
        request.app.state.settings,
        limit=limit,
        before=before,
        path=path,
    )
