"""Internal typed models for read-only Git inspection."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

ChangeScope = str
ChangeType = str


@dataclass(frozen=True, slots=True)
class GitContext:
    repo_id: int
    root: Path
    git_root: Path
    root_mode: str
    index_generation: int


@dataclass(frozen=True, slots=True)
class ChangedFile:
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
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GitStatusData:
    branch: str | None
    head: str | None
    head_short: str | None
    detached: bool
    empty_repo: bool
    changed: tuple[ChangedFile, ...]
    staged_count: int
    unstaged_count: int
    untracked_count: int
    conflicted_count: int
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DiffLine:
    kind: str
    old_line: int | None
    new_line: int | None
    content: str


@dataclass(frozen=True, slots=True)
class DiffHunk:
    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    lines: tuple[DiffLine, ...]


@dataclass(frozen=True, slots=True)
class FileDiff:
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
    hunks: tuple[DiffHunk, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CommitInfo:
    hash: str
    short_hash: str
    author_name: str
    author_email: str
    committed_at: str
    subject: str
    parents: tuple[str, ...]
    changed_files: tuple[str, ...] = ()
    file_count: int = 0
    files_truncated: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GitExecution:
    stdout: bytes
    stderr: bytes
    returncode: int
    timed_out: bool = False
    truncated: bool = False
