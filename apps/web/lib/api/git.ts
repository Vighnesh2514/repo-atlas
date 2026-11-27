/**
 * Read-only Git intelligence client.
 *
 * The browser only talks to the same-origin API; Git commands and absolute
 * repository paths never enter this module.
 */

import { ApiError, apiFetch } from "@/lib/api/client";

/** Git commands may legitimately take longer than the default API timeout. */
export const GIT_REQUEST_TIMEOUT_MS = 20_000;

export type GitChangeScope = "all" | "staged" | "unstaged" | "untracked";
export type GitDiffScope = "staged" | "unstaged" | "working" | "untracked";

export interface GitMeta {
  branch: string | null;
  head: string | null;
  head_short: string | null;
  detached: boolean;
  empty_repo: boolean;
}

export interface GitStatus {
  repo_id: number;
  available: boolean;
  is_git: boolean;
  root_mode: string;
  error_code: string | null;
  error_message: string | null;
  branch: string | null;
  head: string | null;
  head_short: string | null;
  detached: boolean;
  empty_repo: boolean;
  dirty: boolean;
  staged_count: number;
  unstaged_count: number;
  untracked_count: number;
  conflicted_count: number;
  limitations: string[];
  git: Partial<GitMeta>;
}

export interface GitChange {
  path: string;
  old_path: string | null;
  change_type: string;
  staged_status: string | null;
  unstaged_status: string | null;
  staged: boolean;
  unstaged: boolean;
  untracked: boolean;
  binary: boolean;
  additions: number | null;
  deletions: number | null;
  index_state: string;
  index_generation: number | null;
  warnings: string[];
}

export interface GitChanges {
  repo_id: number;
  scope: string;
  page: number;
  page_size: number;
  total: number;
  has_more: boolean;
  changes: GitChange[];
  git: Partial<GitMeta>;
  limitations: string[];
}

export interface GitDiffLine {
  kind: "added" | "removed" | "context";
  old_line: number | null;
  new_line: number | null;
  content: string;
}

export interface GitDiffHunk {
  old_start: number;
  old_lines: number;
  new_start: number;
  new_lines: number;
  lines: GitDiffLine[];
}

export interface GitFileDiff {
  path: string;
  old_path: string | null;
  change_type: string;
  scope: string;
  old_mode: string | null;
  new_mode: string | null;
  binary: boolean;
  truncated: boolean;
  additions: number;
  deletions: number;
  hunks: GitDiffHunk[];
  warnings: string[];
}

export interface GitCommit {
  hash: string;
  short_hash: string;
  author: string;
  committed_at: string;
  subject: string;
  parents: string[];
  changed_files: string[];
  file_count: number;
  files_truncated: boolean;
  warnings: string[];
}

export interface GitCommits {
  repo_id: number;
  commits: GitCommit[];
  returned: number;
  limit: number;
  has_more: boolean;
  empty_repo: boolean;
  warnings: string[];
}

function asRecord(value: unknown, what: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ApiError(`Unexpected ${what} response from the API.`);
  }
  return value as Record<string, unknown>;
}

function asString(value: unknown, what: string): string {
  if (typeof value !== "string") {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asNullableString(value: unknown, what: string): string | null {
  return value === null ? null : asString(value, what);
}

function asNumber(value: unknown, what: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asNullableNumber(value: unknown, what: string): number | null {
  return value === null ? null : asNumber(value, what);
}

function asBoolean(value: unknown, what: string): boolean {
  if (typeof value !== "boolean") {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asArray(value: unknown, what: string): unknown[] {
  if (!Array.isArray(value)) {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asStringArray(value: unknown, what: string): string[] {
  return asArray(value, what).map((item) => asString(item, what));
}

function parseMeta(value: unknown): Partial<GitMeta> {
  const record = asRecord(value, "Git metadata");
  const meta: Partial<GitMeta> = {};
  if (record.branch !== undefined) {
    meta.branch = asNullableString(record.branch, "Git branch");
  }
  if (record.head !== undefined) {
    meta.head = asNullableString(record.head, "Git HEAD");
  }
  if (record.head_short !== undefined) {
    meta.head_short = asNullableString(record.head_short, "Git short HEAD");
  }
  if (record.detached !== undefined) {
    meta.detached = asBoolean(record.detached, "Git detached flag");
  }
  if (record.empty_repo !== undefined) {
    meta.empty_repo = asBoolean(record.empty_repo, "Git empty flag");
  }
  return meta;
}

function parseStatus(value: unknown): GitStatus {
  const record = asRecord(value, "Git status");
  return {
    repo_id: asNumber(record.repo_id, "Git repository id"),
    available: asBoolean(record.available, "Git availability"),
    is_git: asBoolean(record.is_git, "Git repository flag"),
    root_mode: asString(record.root_mode, "Git root mode"),
    error_code: asNullableString(record.error_code, "Git error code"),
    error_message: asNullableString(record.error_message, "Git error message"),
    branch: asNullableString(record.branch, "Git branch"),
    head: asNullableString(record.head, "Git HEAD"),
    head_short: asNullableString(record.head_short, "Git short HEAD"),
    detached: asBoolean(record.detached, "Git detached flag"),
    empty_repo: asBoolean(record.empty_repo, "Git empty flag"),
    dirty: asBoolean(record.dirty, "Git dirty flag"),
    staged_count: asNumber(record.staged_count, "Git staged count"),
    unstaged_count: asNumber(record.unstaged_count, "Git unstaged count"),
    untracked_count: asNumber(record.untracked_count, "Git untracked count"),
    conflicted_count: asNumber(record.conflicted_count, "Git conflict count"),
    limitations: asStringArray(record.limitations, "Git limitations"),
    git: parseMeta(record.git),
  };
}

function parseChange(value: unknown): GitChange {
  const record = asRecord(value, "Git change");
  return {
    path: asString(record.path, "change path"),
    old_path: asNullableString(record.old_path, "change old path"),
    change_type: asString(record.change_type, "change type"),
    staged_status: asNullableString(record.staged_status, "staged status"),
    unstaged_status: asNullableString(record.unstaged_status, "unstaged status"),
    staged: asBoolean(record.staged, "staged flag"),
    unstaged: asBoolean(record.unstaged, "unstaged flag"),
    untracked: asBoolean(record.untracked, "untracked flag"),
    binary: asBoolean(record.binary, "binary flag"),
    additions: asNullableNumber(record.additions, "additions"),
    deletions: asNullableNumber(record.deletions, "deletions"),
    index_state: asString(record.index_state, "index state"),
    index_generation: asNullableNumber(record.index_generation, "index generation"),
    warnings: asStringArray(record.warnings, "change warnings"),
  };
}

function parseChanges(value: unknown): GitChanges {
  const record = asRecord(value, "Git changes");
  return {
    repo_id: asNumber(record.repo_id, "changes repository id"),
    scope: asString(record.scope, "changes scope"),
    page: asNumber(record.page, "changes page"),
    page_size: asNumber(record.page_size, "changes page size"),
    total: asNumber(record.total, "changes total"),
    has_more: asBoolean(record.has_more, "changes has more"),
    changes: asArray(record.changes, "Git changes").map(parseChange),
    git: parseMeta(record.git),
    limitations: asStringArray(record.limitations, "changes limitations"),
  };
}

function parseDiffLine(value: unknown): GitDiffLine {
  const record = asRecord(value, "Git diff line");
  const kind = asString(record.kind, "diff line kind");
  if (kind !== "added" && kind !== "removed" && kind !== "context") {
    throw new ApiError("The API returned an invalid Git diff line kind.");
  }
  return {
    kind,
    old_line: asNullableNumber(record.old_line, "diff old line"),
    new_line: asNullableNumber(record.new_line, "diff new line"),
    content: asString(record.content, "diff line content"),
  };
}

function parseHunk(value: unknown): GitDiffHunk {
  const record = asRecord(value, "Git diff hunk");
  return {
    old_start: asNumber(record.old_start, "hunk old start"),
    old_lines: asNumber(record.old_lines, "hunk old lines"),
    new_start: asNumber(record.new_start, "hunk new start"),
    new_lines: asNumber(record.new_lines, "hunk new lines"),
    lines: asArray(record.lines, "hunk lines").map(parseDiffLine),
  };
}

function parseDiff(value: unknown): GitFileDiff {
  const record = asRecord(value, "Git diff");
  return {
    path: asString(record.path, "diff path"),
    old_path: asNullableString(record.old_path, "diff old path"),
    change_type: asString(record.change_type, "diff change type"),
    scope: asString(record.scope, "diff scope"),
    old_mode: asNullableString(record.old_mode, "diff old mode"),
    new_mode: asNullableString(record.new_mode, "diff new mode"),
    binary: asBoolean(record.binary, "diff binary flag"),
    truncated: asBoolean(record.truncated, "diff truncated flag"),
    additions: asNumber(record.additions, "diff additions"),
    deletions: asNumber(record.deletions, "diff deletions"),
    hunks: asArray(record.hunks, "diff hunks").map(parseHunk),
    warnings: asStringArray(record.warnings, "diff warnings"),
  };
}

function parseCommit(value: unknown): GitCommit {
  const record = asRecord(value, "Git commit");
  return {
    hash: asString(record.hash, "commit hash"),
    short_hash: asString(record.short_hash, "commit short hash"),
    author: asString(record.author, "commit author"),
    committed_at: asString(record.committed_at, "commit timestamp"),
    subject: asString(record.subject, "commit subject"),
    parents: asStringArray(record.parents, "commit parents"),
    changed_files: asStringArray(record.changed_files, "commit files"),
    file_count: asNumber(record.file_count, "commit file count"),
    files_truncated: asBoolean(record.files_truncated, "commit files truncated"),
    warnings: asStringArray(record.warnings, "commit warnings"),
  };
}

function parseCommits(value: unknown): GitCommits {
  const record = asRecord(value, "Git commits");
  return {
    repo_id: asNumber(record.repo_id, "commits repository id"),
    commits: asArray(record.commits, "commits").map(parseCommit),
    returned: asNumber(record.returned, "commits returned"),
    limit: asNumber(record.limit, "commits limit"),
    has_more: asBoolean(record.has_more, "commits has more"),
    empty_repo: asBoolean(record.empty_repo, "commits empty flag"),
    warnings: asStringArray(record.warnings, "commits warnings"),
  };
}

export async function fetchGitStatus(repoId: number): Promise<GitStatus> {
  return parseStatus(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/git/status`, {
      timeoutMs: GIT_REQUEST_TIMEOUT_MS,
    }),
  );
}

export async function fetchGitChanges(
  repoId: number,
  options: { scope?: GitChangeScope; page?: number; pageSize?: number } = {},
): Promise<GitChanges> {
  const params = new URLSearchParams({
    scope: options.scope ?? "all",
    page: String(options.page ?? 1),
    page_size: String(options.pageSize ?? 100),
  });
  return parseChanges(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/git/changes?${params.toString()}`,
      { timeoutMs: GIT_REQUEST_TIMEOUT_MS },
    ),
  );
}

export async function fetchGitDiff(
  repoId: number,
  options: { path: string; scope?: GitDiffScope; context?: number },
): Promise<GitFileDiff> {
  const params = new URLSearchParams({
    path: options.path,
    scope: options.scope ?? "working",
    context: String(options.context ?? 3),
  });
  return parseDiff(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/git/diff?${params.toString()}`, {
      timeoutMs: GIT_REQUEST_TIMEOUT_MS,
    }),
  );
}

export async function fetchGitCommits(
  repoId: number,
  options: { limit?: number; before?: string; path?: string } = {},
): Promise<GitCommits> {
  const params = new URLSearchParams({ limit: String(options.limit ?? 25) });
  if (options.before) {
    params.set("before", options.before);
  }
  if (options.path) {
    params.set("path", options.path);
  }
  return parseCommits(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/git/commits?${params.toString()}`,
      { timeoutMs: GIT_REQUEST_TIMEOUT_MS },
    ),
  );
}

export function friendlyGitError(code: string | undefined, message: string): string {
  switch (code) {
    case "git_not_available":
      return "Git is not installed or could not be started on this machine.";
    case "git_not_repository":
      return "This directory is not a usable Git repository.";
    case "git_worktree_required":
      return "This path is not a usable Git worktree.";
    case "git_ownership_rejected":
      return "Git rejected this repository because of file ownership.";
    case "git_nested_root_unsupported":
      return "This directory is inside a larger Git worktree; nested roots are not supported yet.";
    case "git_timeout":
      return "Git inspection timed out. Try again or inspect a smaller change set.";
    case "git_output_too_large":
      return "Git output exceeded the configured limit.";
    case "git_invalid_reference":
      return "The selected Git revision is not valid.";
    case "git_change_not_found":
      return "That file is not a changed file in the selected Git scope.";
    case "git_scope_mismatch":
      return "This file requires a different Git diff scope.";
    case "git_external_gitdir_unsupported":
    case "git_metadata_outside":
    case "git_alternates_outside":
      return "This repository uses Git metadata outside the registered directory. That layout is not supported.";
    case "git_metadata_unsafe":
    case "git_metadata_invalid":
    case "git_metadata_unreadable":
    case "git_metadata_missing":
      return "The repository's Git metadata could not be inspected safely.";
    case "git_empty_repository":
      return "This repository has no commit to compare against yet.";
    case "git_file_not_found":
      return "The selected file no longer exists.";
    case "sensitive_file":
      return "This file looks like it contains credentials and is not displayed.";
    default:
      return message;
  }
}
