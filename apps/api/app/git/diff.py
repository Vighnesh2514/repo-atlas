"""Bounded file diff and untracked-file preview for read-only Git inspection."""

from __future__ import annotations

import sqlite3
import re

from app.core.config import Settings
from app.core.paths import resolve_within_root
from app.core.security import contains_secret_patterns, is_secret_file
from app.git.changes import read_status
from app.git.errors import GitInspectionError
from app.git.models import ChangedFile, DiffHunk, DiffLine, FileDiff, GitContext
from app.git.paths import normalize_git_path
from app.git.repository import require_exact_repository, validate_repository_metadata
from app.git.runner import GitRunner
from app.indexer.filters import looks_binary

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _file_for_path(
    connection: sqlite3.Connection,
    context: GitContext,
    runner: GitRunner,
    path: str,
) -> tuple[ChangedFile, dict[str, object]]:
    status, meta = read_status(connection, context, runner)
    for item in status.changed:
        if item.path == path or item.old_path == path:
            return item, meta
    raise GitInspectionError(
        "The requested file is not a changed file in this Git scope.",
        code="git_change_not_found",
        status_code=404,
    )


def _parse_unified_diff(
    output: bytes,
) -> tuple[tuple[DiffHunk, ...], int, int, bool, str | None, str | None, list[str]]:
    warnings: list[str] = []
    binary = b"Binary files " in output or b"GIT binary patch" in output
    old_mode: str | None = None
    new_mode: str | None = None
    hunks: list[DiffHunk] = []
    current: dict[str, object] | None = None
    old_line = 0
    new_line = 0
    additions = 0
    deletions = 0

    for raw_line in output.splitlines():
        line = raw_line.decode("utf-8", "replace")
        if line.startswith("old mode "):
            old_mode = line[len("old mode ") :].strip()
            continue
        if line.startswith("new mode "):
            new_mode = line[len("new mode ") :].strip()
            continue
        match = _HUNK.match(line)
        if match:
            if current is not None:
                hunks.append(_hunk_from_dict(current))
            old_start = int(match.group(1))
            old_count = int(match.group(2) or "1")
            new_start = int(match.group(3))
            new_count = int(match.group(4) or "1")
            current = {
                "old_start": old_start,
                "old_lines": old_count,
                "new_start": new_start,
                "new_lines": new_count,
                "lines": [],
            }
            old_line = old_start
            new_line = new_start
            continue
        if current is None:
            continue
        if line.startswith("\\ No newline at end of file"):
            continue
        if not line:
            # A blank diff content line is normally a context line with a
            # leading space, which splitlines preserves. A truly empty line
            # is malformed; keep it as context without changing counters.
            content = ""
            kind = "context"
        elif line[0] in {"+", "-", " "}:
            kind = {"+": "added", "-": "removed", " ": "context"}[line[0]]
            content = line[1:]
        else:
            # Metadata lines are not part of a hunk body.
            continue
        if kind == "added":
            lines = current["lines"]
            assert isinstance(lines, list)
            lines.append(DiffLine("added", None, new_line, content))
            new_line += 1
            additions += 1
        elif kind == "removed":
            lines = current["lines"]
            assert isinstance(lines, list)
            lines.append(DiffLine("removed", old_line, None, content))
            old_line += 1
            deletions += 1
        else:
            lines = current["lines"]
            assert isinstance(lines, list)
            lines.append(DiffLine("context", old_line, new_line, content))
            old_line += 1
            new_line += 1

    if current is not None:
        hunks.append(_hunk_from_dict(current))
    return tuple(hunks), additions, deletions, binary, old_mode, new_mode, warnings


def _hunk_from_dict(value: dict[str, object]) -> DiffHunk:
    return DiffHunk(
        old_start=int(value["old_start"]),
        old_lines=int(value["old_lines"]),
        new_start=int(value["new_start"]),
        new_lines=int(value["new_lines"]),
        lines=tuple(value["lines"]),  # type: ignore[arg-type]
    )


def _read_untracked(
    context: GitContext, settings: Settings, path: str
) -> FileDiff:
    warnings: list[str] = []
    if is_secret_file(path.rsplit("/", 1)[-1]):
        raise GitInspectionError(
            "This file looks like it contains credentials and is not displayed.",
            code="sensitive_file",
            status_code=403,
        )
    target = resolve_within_root(context.root, tuple(path.split("/")))
    if not target.is_file():
        raise GitInspectionError(
            "The untracked file is no longer present.",
            code="git_file_not_found",
            status_code=404,
        )
    try:
        size = target.stat().st_size
    except OSError as exc:
        raise GitInspectionError(
            "The untracked file could not be read.",
            code="git_file_unreadable",
            status_code=403,
        ) from exc
    max_bytes = min(settings.max_file_bytes, settings.git_max_diff_bytes)
    try:
        with target.open("rb") as handle:
            source = handle.read(max_bytes + 1)
    except PermissionError as exc:
        raise GitInspectionError(
            "Permission denied while reading the untracked file.",
            code="git_file_unreadable",
            status_code=403,
        ) from exc
    except OSError as exc:
        raise GitInspectionError(
            "The untracked file could not be read.",
            code="git_file_unreadable",
            status_code=404,
        ) from exc
    truncated = len(source) > max_bytes or size > max_bytes
    if looks_binary(source[:8192]):
        return FileDiff(
            path=path,
            old_path=None,
            change_type="untracked",
            scope="untracked",
            old_mode=None,
            new_mode=None,
            binary=True,
            truncated=truncated,
            additions=0,
            deletions=0,
            hunks=(),
            warnings=("Binary untracked file is not rendered as text.",),
        )
    text = source[:max_bytes].decode("utf-8", "replace")
    if contains_secret_patterns(text):
        raise GitInspectionError(
            "This file looks like it contains credentials and is not displayed.",
            code="sensitive_file",
            status_code=403,
        )
    lines = text.splitlines()
    numbered = tuple(
        DiffLine("added", None, index + 1, line) for index, line in enumerate(lines)
    )
    if truncated:
        warnings.append("Untracked file preview was truncated by the configured limit.")
    return FileDiff(
        path=path,
        old_path=None,
        change_type="untracked",
        scope="untracked",
        old_mode=None,
        new_mode=None,
        binary=False,
        truncated=truncated,
        additions=len(lines),
        deletions=0,
        hunks=(
            DiffHunk(
                old_start=0,
                old_lines=0,
                new_start=1 if lines else 0,
                new_lines=len(lines),
                lines=numbered,
            ),
        )
        if lines
        else (),
        warnings=tuple(warnings),
    )


def read_file_diff(
    connection: sqlite3.Connection,
    context: GitContext,
    runner: GitRunner,
    settings: Settings,
    *,
    path: str,
    scope: str,
    context_lines: int,
) -> FileDiff:
    require_exact_repository(context)
    if scope not in {"staged", "unstaged", "working", "untracked"}:
        raise GitInspectionError(
            "The requested Git diff scope is not supported.",
            code="git_invalid_scope",
            status_code=422,
        )
    rel_path = normalize_git_path(path)
    item, meta = _file_for_path(connection, context, runner, rel_path)

    if is_secret_file(item.path.rsplit("/", 1)[-1]) or (
        item.old_path is not None
        and is_secret_file(item.old_path.rsplit("/", 1)[-1])
    ):
        raise GitInspectionError(
            "This file looks like it contains credentials and is not displayed.",
            code="sensitive_file",
            status_code=403,
        )

    if scope == "untracked":
        if not item.untracked:
            raise GitInspectionError(
                "This file is not untracked.",
                code="git_change_not_found",
                status_code=404,
            )
        return _read_untracked(context, settings, item.path)

    if item.untracked:
        raise GitInspectionError(
            "Untracked files require scope=untracked.",
            code="git_scope_mismatch",
            status_code=422,
        )

    if scope == "working" and bool(meta.get("empty_repo")):
        raise GitInspectionError(
            "A working-tree diff against HEAD is unavailable before the first commit. "
            "Use staged or untracked scope.",
            code="git_empty_repository",
            status_code=409,
        )

    args = ["diff"]
    if scope == "staged":
        args.append("--cached")
    elif scope == "working":
        args.append("HEAD")
    args.extend(
        [
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            f"--unified={max(0, min(context_lines, 10))}",
            "--find-renames",
            "--",
            item.path,
        ]
    )
    if item.old_path and item.old_path != item.path:
        args.append(item.old_path)

    validate_repository_metadata(context, runner)
    result = runner.run(
        context.root,
        args,
        max_stdout=settings.git_max_diff_bytes,
    )
    if result.timed_out:
        raise GitInspectionError(
            "Git diff timed out.",
            code="git_timeout",
            status_code=504,
        )
    if result.returncode != 0 and not result.truncated:
        raise GitInspectionError(
            "Git diff could not be produced.",
            code="git_command_failed",
            status_code=502,
        )
    if contains_secret_patterns(result.stdout.decode("utf-8", "replace")):
        raise GitInspectionError(
            "This diff looks like it contains credentials and is not displayed.",
            code="sensitive_file",
            status_code=403,
        )

    hunks, additions, deletions, binary, old_mode, new_mode, warnings = _parse_unified_diff(
        result.stdout
    )
    binary = binary or item.binary
    if result.truncated:
        warnings.append("Diff output was truncated by the configured limit.")
    if binary and not hunks:
        warnings.append("Binary file content is not rendered as text.")
    return FileDiff(
        path=item.path,
        old_path=item.old_path,
        change_type=item.change_type,
        scope=scope,
        old_mode=old_mode,
        new_mode=new_mode,
        binary=binary,
        truncated=result.truncated,
        additions=additions,
        deletions=deletions,
        hunks=hunks,
        warnings=tuple(dict.fromkeys(warnings)),
    )


def file_diff_payload(diff: FileDiff) -> dict[str, object]:
    return {
        "path": diff.path,
        "old_path": diff.old_path,
        "change_type": diff.change_type,
        "scope": diff.scope,
        "old_mode": diff.old_mode,
        "new_mode": diff.new_mode,
        "binary": diff.binary,
        "truncated": diff.truncated,
        "additions": diff.additions,
        "deletions": diff.deletions,
        "hunks": [
            {
                "old_start": hunk.old_start,
                "old_lines": hunk.old_lines,
                "new_start": hunk.new_start,
                "new_lines": hunk.new_lines,
                "lines": [
                    {
                        "kind": line.kind,
                        "old_line": line.old_line,
                        "new_line": line.new_line,
                        "content": line.content,
                    }
                    for line in hunk.lines
                ],
            }
            for hunk in diff.hunks
        ],
        "warnings": list(diff.warnings),
    }
