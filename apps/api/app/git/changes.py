"""Parse Git porcelain v2 status and expose bounded changed-file lists."""

from __future__ import annotations

import sqlite3

from app.core.config import Settings
from app.git.paths import normalize_git_path
from app.git.errors import GitInspectionError, classify_git_failure
from app.git.models import ChangedFile, GitContext, GitStatusData
from app.git.repository import validate_repository_metadata
from app.git.runner import GitRunner
from app.indexer.filters import is_known_binary

_VALID_SCOPES = frozenset({"all", "staged", "unstaged", "untracked"})


def _decode_path(raw: bytes) -> tuple[str | None, str | None]:
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, "A Git path was not valid UTF-8 and was skipped."
    try:
        rel = normalize_git_path(value)
    except Exception:
        return None, "A Git path was outside the repository and was skipped."
    return rel, None


def _change_type(status: str, old_path: str | None) -> str:
    if status.startswith("?"):
        return "untracked"
    if old_path is not None:
        return "copied" if "C" in status else "renamed"
    if "U" in status:
        return "unmerged"
    effective = status[1] if len(status) > 1 and status[1] != "." else status[0]
    return {
        "A": "added",
        "D": "deleted",
        "M": "modified",
        "T": "type_changed",
        "R": "renamed",
        "C": "copied",
        "U": "unmerged",
    }.get(effective, "modified")


def _parse_numstat(
    runner: GitRunner,
    context: GitContext,
    *,
    staged: bool,
) -> tuple[dict[str, tuple[int | None, int | None, bool]], list[str]]:
    args = ["diff", "--numstat", "-z", "--no-ext-diff", "--no-textconv", "--no-color"]
    if staged:
        args.insert(1, "--cached")
    result = runner.run(context.root, args)
    if result.timed_out:
        return {}, ["Git numstat timed out; line counts are unavailable."]
    if result.truncated:
        return {}, [
            "Git numstat output was truncated; additions/deletions are unavailable for this request."
        ]
    if result.returncode != 0:
        return {}, ["Git numstat was unavailable; line counts are omitted."]

    stats: dict[str, tuple[int | None, int | None, bool]] = {}
    tokens = result.stdout.split(b"\0")
    for token in tokens:
        if not token or b"\t" not in token:
            continue
        parts = token.split(b"\t", 2)
        if len(parts) != 3:
            continue
        added_raw, deleted_raw, raw_path = parts
        path, _warning = _decode_path(raw_path)
        if path is None:
            continue
        binary = added_raw == b"-" or deleted_raw == b"-"
        additions = None if added_raw == b"-" else int(added_raw or b"0")
        deletions = None if deleted_raw == b"-" else int(deleted_raw or b"0")
        previous = stats.get(path)
        if previous is not None:
            previous_add, previous_del, previous_binary = previous
            additions = (
                additions
                if previous_add is None or additions is None
                else previous_add + additions
            )
            deletions = (
                deletions
                if previous_del is None or deletions is None
                else previous_del + deletions
            )
            binary = binary or previous_binary
        stats[path] = (additions, deletions, binary)
    return stats, []


def _index_rows(
    connection: sqlite3.Connection, repo_id: int, paths: list[str]
) -> dict[str, bool]:
    rows: dict[str, bool] = {}
    unique = sorted(set(paths))
    for offset in range(0, len(unique), 500):
        chunk = unique[offset : offset + 500]
        placeholders = ",".join("?" for _ in chunk)
        found = connection.execute(
            f"SELECT rel_path FROM files WHERE repo_id = ? AND rel_path IN ({placeholders})",
            [repo_id, *chunk],
        ).fetchall()
        rows.update({str(row["rel_path"]): True for row in found})
    return rows


def _status_changes(
    *,
    stdout: bytes,
    connection: sqlite3.Connection,
    repo_id: int,
    index_generation: int,
    staged_stats: dict[str, tuple[int | None, int | None, bool]],
    unstaged_stats: dict[str, tuple[int | None, int | None, bool]],
) -> tuple[tuple[ChangedFile, ...], tuple[str, ...], dict[str, object]]:
    warnings: list[str] = []
    records: list[dict[str, object]] = []
    branch: str | None = None
    head: str | None = None
    detached = False
    empty_repo = False

    tokens = stdout.split(b"\0")
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token:
            continue
        if token.startswith(b"# "):
            header = token[2:].decode("utf-8", "replace")
            if header.startswith("branch.oid "):
                value = header[len("branch.oid ") :].strip()
                if value and value != "(initial)":
                    head = value
                else:
                    empty_repo = True
            elif header.startswith("branch.head "):
                value = header[len("branch.head ") :].strip()
                detached = value == "(detached)"
                branch = None if detached or value == "(unknown)" else value
            continue

        kind = token[:2]
        max_fields = 8 if kind == b"1 " else 9 if kind == b"2 " else 10
        fields = token.split(b" ", max_fields)
        old_path: str | None = None
        if kind == b"2 " and index < len(tokens):
            old_path, warning = _decode_path(tokens[index])
            index += 1
            if warning:
                warnings.append(warning)

        if kind == b"? ":
            raw_path = token[2:]
            status = "??"
            staged = False
            unstaged = False
            untracked = True
            conflicted = False
        elif kind in {b"1 ", b"2 "}:
            if kind == b"1 " and len(fields) < 9:
                warnings.append("A Git status record was malformed and was skipped.")
                continue
            if kind == b"2 " and len(fields) < 10:
                warnings.append("A Git rename record was malformed and was skipped.")
                continue
            status_bytes = fields[1]
            status = status_bytes.decode("ascii", "replace")
            raw_path = fields[8] if kind == b"1 " else fields[9]
            staged = status[0] != "."
            unstaged = status[1] != "." if len(status) > 1 else False
            untracked = False
            conflicted = "U" in status
        elif kind == b"u ":
            if len(fields) < 11:
                warnings.append("A Git conflict record was malformed and was skipped.")
                continue
            status = fields[1].decode("ascii", "replace")
            raw_path = fields[10]
            staged = True
            unstaged = True
            untracked = False
            conflicted = True
        else:
            continue

        path, warning = _decode_path(raw_path)
        if warning:
            warnings.append(warning)
            continue
        if path is None:
            continue
        records.append(
            {
                "path": path,
                "old_path": old_path,
                "status": status,
                "staged": staged,
                "unstaged": unstaged,
                "untracked": untracked,
                "conflicted": conflicted,
            }
        )

    if not head:
        empty_repo = True

    index_rows = _index_rows(
        connection,
        repo_id,
        [str(record["path"]) for record in records],
    )
    changes: list[ChangedFile] = []
    for record in records:
        path = str(record["path"])
        old_path = record["old_path"] if isinstance(record["old_path"], str) else None
        status = str(record["status"])
        untracked = bool(record["untracked"])
        staged = bool(record["staged"])
        unstaged = bool(record["unstaged"])
        staged_stat = staged_stats.get(path)
        unstaged_stat = unstaged_stats.get(path)
        additions: int | None = None
        deletions: int | None = None
        binary = is_known_binary(path)
        for stat in (staged_stat, unstaged_stat):
            if stat is None:
                continue
            stat_add, stat_del, stat_binary = stat
            binary = binary or stat_binary
            if stat_add is not None:
                additions = (additions or 0) + stat_add
            if stat_del is not None:
                deletions = (deletions or 0) + stat_del
        indexed = path in index_rows
        if untracked:
            index_state = "unindexed"
            warnings.append(f"{path}: untracked files are not part of the index.")
        elif str(record["status"])[0:1] == "D" or (
            len(str(record["status"])) > 1 and str(record["status"])[1:2] == "D"
        ):
            index_state = "deleted_in_index" if indexed else "deleted_not_indexed"
            warnings.append(f"{path}: deleted files have no reliable current graph node.")
        elif not indexed:
            index_state = "unindexed"
            warnings.append(f"{path}: change is not in the current index; re-index for graph analysis.")
        else:
            index_state = "indexed"
            if _change_type(status, old_path) in {"modified", "renamed", "copied"}:
                warnings.append(
                    f"{path}: the index may not yet reflect this working-tree change."
                )
        changes.append(
            ChangedFile(
                path=path,
                old_path=old_path,
                change_type=_change_type(status, old_path),
                staged_status=(
                    status[0]
                    if not untracked and status[0:1] not in {"", "."}
                    else None
                ),
                unstaged_status=(
                    status[1]
                    if not untracked
                    and len(status) > 1
                    and status[1] not in {".", "?"}
                    else None
                ),
                staged=staged,
                unstaged=unstaged,
                untracked=untracked,
                binary=binary,
                additions=additions,
                deletions=deletions,
                index_state=index_state,
                index_generation=index_generation,
                warnings=tuple(
                    warning
                    for warning in [*warnings]
                    if warning.startswith(f"{path}:")
                ),
            )
        )

    changes.sort(key=lambda item: (item.path.casefold(), item.path))
    meta = {
        "branch": branch,
        "head": head,
        "head_short": head[:7] if head else None,
        "detached": detached,
        "empty_repo": empty_repo,
        "staged_count": sum(1 for item in changes if item.staged),
        "unstaged_count": sum(1 for item in changes if item.unstaged),
        "untracked_count": sum(1 for item in changes if item.untracked),
        "conflicted_count": sum(1 for item in changes if item.change_type == "unmerged"),
    }
    return tuple(changes), tuple(dict.fromkeys(warnings)), meta


def read_status(
    connection: sqlite3.Connection,
    context: GitContext,
    runner: GitRunner,
) -> tuple[GitStatusData, dict[str, object]]:
    validate_repository_metadata(context, runner)
    result = runner.run(
        context.root,
        [
            "status",
            "--porcelain=v2",
            "-z",
            "--branch",
            "--untracked-files=all",
            "--ignore-submodules=none",
        ],
    )
    if result.timed_out:
        raise GitInspectionError(
            "Git status timed out.",
            code="git_timeout",
            status_code=504,
        )
    if result.returncode != 0 and not result.truncated:
        raise classify_git_failure(result.stderr, result.returncode)

    warning_list: list[str] = []
    if result.truncated:
        warning_list.append("Git status output was truncated by the server limit.")
    staged_stats, staged_warnings = _parse_numstat(runner, context, staged=True)
    unstaged_stats, unstaged_warnings = _parse_numstat(runner, context, staged=False)
    warning_list.extend(staged_warnings)
    warning_list.extend(unstaged_warnings)
    changes, parse_warnings, meta = _status_changes(
        stdout=result.stdout,
        connection=connection,
        repo_id=context.repo_id,
        index_generation=context.index_generation,
        staged_stats=staged_stats,
        unstaged_stats=unstaged_stats,
    )
    warning_list.extend(parse_warnings)
    return (
        GitStatusData(
            branch=meta["branch"],  # type: ignore[arg-type]
            head=meta["head"],  # type: ignore[arg-type]
            head_short=meta["head_short"],  # type: ignore[arg-type]
            detached=bool(meta["detached"]),
            empty_repo=bool(meta["empty_repo"]),
            changed=changes,
            staged_count=int(meta["staged_count"]),
            unstaged_count=int(meta["unstaged_count"]),
            untracked_count=int(meta["untracked_count"]),
            conflicted_count=int(meta["conflicted_count"]),
            warnings=tuple(dict.fromkeys(warning_list)),
        ),
        meta,
    )


def _bounded_warnings(warnings: tuple[str, ...], limit: int = 50) -> list[str]:
    unique = list(dict.fromkeys(warnings))
    if len(unique) <= limit:
        return unique
    omitted = len(unique) - limit
    return [*unique[:limit], f"{omitted} additional Git warning(s) omitted."]


def changed_file_payload(item: ChangedFile) -> dict[str, object]:
    return {
        "path": item.path,
        "old_path": item.old_path,
        "change_type": item.change_type,
        "staged_status": item.staged_status,
        "unstaged_status": item.unstaged_status,
        "staged": item.staged,
        "unstaged": item.unstaged,
        "untracked": item.untracked,
        "binary": item.binary,
        "additions": item.additions,
        "deletions": item.deletions,
        "index_state": item.index_state,
        "index_generation": item.index_generation,
        "warnings": list(item.warnings),
    }


def status_payload(
    connection: sqlite3.Connection, context: GitContext, runner: GitRunner
) -> dict[str, object]:
    if context.root_mode != "exact":
        return {
            "repo_id": context.repo_id,
            "available": False,
            "is_git": True,
            "root_mode": context.root_mode,
            "error_code": "git_nested_root_unsupported",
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
            "limitations": [
                "The registered directory is inside a larger Git worktree. "
                "Only exact-root Git repositories are supported in this phase."
            ],
            "git": {},
        }
    status, meta = read_status(connection, context, runner)
    limitations = _bounded_warnings(status.warnings)
    return {
        "repo_id": context.repo_id,
        "available": True,
        "is_git": True,
        "root_mode": context.root_mode,
        "branch": status.branch,
        "head": status.head,
        "head_short": status.head_short,
        "detached": status.detached,
        "empty_repo": status.empty_repo,
        "dirty": bool(status.changed),
        "staged_count": status.staged_count,
        "unstaged_count": status.unstaged_count,
        "untracked_count": status.untracked_count,
        "conflicted_count": status.conflicted_count,
        "limitations": limitations,
        "git": meta,
    }


def _scope_matches(item: ChangedFile, scope: str) -> bool:
    if scope == "all":
        return True
    if scope == "staged":
        return item.staged
    if scope == "unstaged":
        return item.unstaged
    if scope == "untracked":
        return item.untracked
    raise ValueError(f"Unsupported Git change scope: {scope}")


def changes_payload(
    connection: sqlite3.Connection,
    context: GitContext,
    runner: GitRunner,
    settings: Settings,
    *,
    scope: str,
    page: int,
    page_size: int,
) -> dict[str, object]:
    if scope not in _VALID_SCOPES:
        raise GitInspectionError(
            "The requested Git change scope is not supported.",
            code="git_invalid_scope",
            status_code=422,
        )
    page_size = min(max(1, page_size), settings.git_max_files)
    status, meta = read_status(connection, context, runner)
    filtered = [item for item in status.changed if _scope_matches(item, scope)]
    start = max(0, (page - 1) * page_size)
    items = filtered[start : start + page_size]
    return {
        "repo_id": context.repo_id,
        "scope": scope,
        "page": page,
        "page_size": page_size,
        "total": len(filtered),
        "has_more": start + len(items) < len(filtered),
        "changes": [changed_file_payload(item) for item in items],
        "git": meta,
        "limitations": _bounded_warnings(status.warnings),
    }
