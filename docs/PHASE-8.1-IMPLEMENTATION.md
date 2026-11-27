# Phase 8.1 — Git Intelligence

**Status:** complete (27 November 2026)
**Prerequisite:** Phases 1–7.1 at `285d06f`
**Scope:** secure, read-only Git status, changes, file diffs and bounded history

Phase 8.1 adds a local Git inspection workspace. It does not implement change impact analysis, AI
review or report export.

No database migration was added. No Git library was added.

---

## 1. Features

- Git repository detection with exact-root worktree validation.
- Non-Git, fake `.git`, bare repository, missing Git executable and nested-root handling.
- Branch, HEAD, short HEAD, detached HEAD and empty-repository status.
- Staged, unstaged and untracked change detection.
- Added, modified, deleted, renamed, copied, type-changed and unmerged states.
- Additions/deletions and binary flags.
- Per-file staged, unstaged, working-tree and untracked previews.
- Unified diff hunks with old/new line numbers.
- Rename display, binary notice and truncation warnings.
- Bounded recent commit history with changed-file summaries.
- `/changes` workspace with repository/status header, scope tabs, changed-file list, diff viewer,
  source navigation and recent commits.
- Responsive, local-first UI using the existing RepoAtlas design system.

---

## 2. Backend architecture

New package:

```text
apps/api/app/git/
  __init__.py
  errors.py       normalized safe Git errors
  models.py       internal typed models
  runner.py       hardened subprocess runner
  repository.py   worktree detection and exact-root validation
  changes.py      porcelain v2 parser and bounded changed-file list
  diff.py         bounded unified diff and untracked preview
  history.py      bounded commit history
```

New route:

```text
apps/api/app/api/v1/git.py
```

The route registers under `/api/v1/repos/{repo_id}/git/*`.

Git is inspected on demand. Status, diffs and history are not stored in SQLite. Existing repository
records remain the source of repository identity; `repos.is_git` and `repos.git_branch` are not treated
as authoritative.

---

## 3. Git runner security

`GitRunner`:

- Resolves an absolute executable from trusted server settings (`REPO_ATLAS_GIT_EXECUTABLE`, default
  `git`).
- Rejects missing executables with `503 git_not_available`.
- Never accepts an executable or command from request data.
- Uses `subprocess.Popen` with an argument list; no shell.
- Sets an explicit validated working directory.
- Removes inherited `GIT_*` variables.
- Disables prompts, askpass, pager and lazy fetch.
- Sets `GIT_OPTIONAL_LOCKS=0`.
- Disables system config, global config and system attributes.
- Applies `-c` overrides:
  - `core.fsmonitor=false`
  - `core.untrackedCache=false`
  - `core.hooksPath=`
  - `core.pager=cat`
  - `diff.external=`
  - `diff.renames=true`
  - `gc.auto=0`
  - `maintenance.auto=false`
- Uses global flags:
  - `--no-pager`
  - `--no-optional-locks`
  - `--no-replace-objects`
  - `--literal-pathspecs`
- Uses `--no-ext-diff` and `--no-textconv` for diffs.
- Enforces a timeout and bounded stdout/stderr.
- Terminates the process tree on timeout or output-limit overflow.
- Never exposes raw stderr, environment variables, credentials or absolute worktree paths.

Read-only limitation: `git status` may still refresh some index metadata. The app minimizes this with
`GIT_OPTIONAL_LOCKS=0` and `--no-optional-locks`, but does not claim Git writes absolutely nothing to
the index cache.

---

## 4. Repository boundary behavior

Detection runs:

```text
git rev-parse --is-inside-work-tree
git rev-parse --show-toplevel
```

Modes:

- `exact` — Git worktree root equals the registered RepoAtlas root. Fully supported when Git
  metadata is contained inside that root.
- `nested` — registered root is inside a larger worktree. Detected, but reported unsupported in this
  phase.
- Bare repository — rejected with `git_worktree_required`.
- Fake `.git` directory / non-Git directory — reported unavailable.
- Missing executable — reported unavailable.
- Dubious ownership — reported with `git_ownership_rejected`; `safe.directory=*` is never used.

### Git metadata containment

Before any status/diff/history data is returned, the service validates:

- the `.git` metadata location (directory, or file `gitdir:` target when `.git` is a file);
- the presence of a `commondir` marker;
- `git rev-parse --absolute-git-dir`;
- `git rev-parse --git-common-dir`;
- `.git/objects/info/alternates` and `<common-dir>/objects/info/alternates`.

All resolved metadata paths must remain inside the registered repository root. The service:

- resolves symlinks/junctions and compares case-insensitively on Windows;
- rejects a `commondir` marker anywhere in the Git metadata directory;
- requires the resolved Git directory and common directory to be the same path;
- rejects external git directories;
- rejects external common directories;
- rejects external alternates in both the Git directory and the common directory;
- explicitly rejects linked worktrees and relocated common directories until they can be
  sandboxed safely;
- never returns the external metadata path in API responses.

Filesystem metadata checks run before `rev-parse --is-inside-work-tree`, so a `commondir`
redirection is rejected before Git can open an untrusted object store. Metadata containment is
revalidated immediately before object-reading Git commands (status, numstat, diff and history).
This narrows the local concurrent-mutation window; it does not eliminate a race with a process
that can modify the repository metadata while a request is running.

`GET /git/status` returns `200` with `available=false` for repository-level Git unavailability so the UI
can show a useful state. Data endpoints return normalized `409/422/503/504` errors.

---

## 5. API endpoints

### Status

```text
GET /api/v1/repos/{repo_id}/git/status
```

Returns:

- `available`, `is_git`, `root_mode`, optional `error_code`/`error_message`;
- branch, HEAD, short HEAD, detached, empty repository;
- dirty state and staged/unstaged/untracked/conflicted counts;
- limitations.

### Changes

```text
GET /api/v1/repos/{repo_id}/git/changes
  ?scope=all|staged|unstaged|untracked
  &page=1
  &page_size=100
```

Returns paginated changed files with:

- path and old path;
- change type;
- staged/unstaged/untracked flags;
- staged/unstaged status codes;
- binary flag;
- additions/deletions;
- index state and index generation;
- warnings.

### Diff

```text
GET /api/v1/repos/{repo_id}/git/diff
  ?path=<repository-relative path>
  &scope=working|staged|unstaged|untracked
  &context=3
```

Returns:

- file path and old path;
- change type and diff scope;
- old/new mode when Git reports it;
- binary/truncated flags;
- additions/deletions;
- structured hunks with old/new line numbers and added/removed/context lines;
- warnings.

Diff scopes:

- `staged`: index vs HEAD.
- `unstaged`: working tree vs index.
- `working`: working tree vs HEAD; unavailable before the first commit.
- `untracked`: safe working-tree preview, not a Git diff.

### History

```text
GET /api/v1/repos/{repo_id}/git/commits
  ?limit=25
  &before=<commit>
  &path=<optional path>
```

Returns bounded commits with hash, short hash, author, timestamp, subject, parents, changed-file
summary and truncation metadata. The full history is not loaded.

---

## 6. Configuration and limits

```text
REPO_ATLAS_GIT_EXECUTABLE=git
REPO_ATLAS_GIT_TIMEOUT_SECONDS=10
REPO_ATLAS_GIT_MAX_OUTPUT_BYTES=1048576
REPO_ATLAS_GIT_MAX_DIFF_BYTES=512000
REPO_ATLAS_GIT_MAX_FILES=200
REPO_ATLAS_GIT_MAX_COMMITS=50
```

Hard limits:

- Git command timeout: 1-60 seconds.
- Git stdout: 4 KiB-8 MiB.
- Diff output: 4 KiB-8 MiB.
- Changes page size: up to 200 (API cap 500, setting cap lower).
- Commit request: up to 200 (setting cap lower).
- Commit changed-file summary: 50 paths.
- Frontend Git requests use a 20-second client timeout so the default 8-second API timeout cannot
  abort a valid backend Git command.
- Truncated `git diff --numstat` output is treated as unavailable and returns an explicit warning;
  additions/deletions are not silently presented as complete.

---

## 7. Frontend

Route: `/changes`.

Components:

```text
apps/web/app/changes/page.tsx
apps/web/components/changes/changes-view.tsx
apps/web/components/changes/changes-sidebar.tsx
apps/web/components/changes/changes-file-list.tsx
apps/web/components/changes/diff-viewer.tsx
apps/web/components/changes/git-status-header.tsx
apps/web/components/changes/recent-commits.tsx
apps/web/lib/api/git.ts
```

Behavior:

- Repository selector.
- Branch, short HEAD, dirty, detached and empty states.
- Staged/unstaged/untracked counts.
- All/Staged/Unstaged/Untracked filters.
- Changed-file list with status, additions/deletions, binary and index-state labels.
- Unified diff with old/new line numbers, added/removed/context rows.
- Rename source path, binary notice and truncation notice.
- Open in Code Explorer for current non-deleted files.
- Recent commit list.
- Loading, empty, error, Git-unavailable and no-diff states.
- Responsive two-column layout.

No AI review, impact report or export UI is included in Phase 8.1.

---

## 8. Security verification

- No shell execution.
- No request-controlled executable.
- No request-controlled arbitrary Git flags; refs are resolved before use.
- Sanitized environment.
- No prompt, pager, credential helper or remote operation.
- External diff and textconv disabled and regression-tested with malicious config.
- Timeouts and output limits.
- Binary content not decoded.
- Untracked paths contained with `resolve_within_root`.
- Secret scanning covers the complete bounded tracked diff and untracked preview.
- Sensitive-filename protection checks both current and old rename paths.
- Git metadata (`absolute-git-dir`, common dir, `.git` file target, `commondir`, alternates) must stay
  inside the registered root. A `commondir` marker or a Git/common directory mismatch is rejected
  outright; external/linked metadata is unsupported.
- Repository-relative paths only in API responses.
- No Git write commands.
- No new network egress.
- No database migration.

---

## 9. Tests

Backend `tests/test_git_api.py` covers:

- valid Git repo, branch/HEAD, clean tree;
- non-Git directory and fake `.git`;
- empty repo/no HEAD, detached HEAD;
- external `.git` file/gitdir, metadata junction, objects junction, external common dir and external alternates;
- end-to-end Repository A/Repository B `commondir` + external-alternates isolation rejection;
- `commondir` presence, Git/common-directory mismatch, and alternates under a common directory;
- staged, unstaged and untracked counts and scopes;
- staged, unstaged, working and untracked diffs;
- deleted, renamed, binary and spaced/Unicode paths;
- bounded commit history and `before` pagination;
- missing Git executable;
- timeout normalization;
- output-limit and numstat truncation;
- tracked/untracked secrets before and after 16 KiB;
- renamed secret filenames in both directions;
- incompatible untracked diff scopes;
- repository isolation and path traversal/absolute path rejection;
- malicious textconv and external-diff configuration.

Frontend `tests/changes.test.tsx` and `tests/git-client.test.ts` cover:

- Git status and changed files;
- unified diff rendering;
- scope filtering and staged diff request;
- untracked file preview request;
- rename, binary and truncation display;
- Git unavailable, no-changes, loading and diff-error states;
- recent commits;
- Git client timeout allowance.

Regression results are recorded in the Phase 8.1 completion report.

```text
Backend: 344 passed
Frontend: 84 passed across 15 files
Python compileall: passed
ESLint: passed
TypeScript: passed
Production build: passed
```

---

## 10. Known limitations

1. Only exact-root Git worktrees whose Git metadata is contained inside the registered root are
   supported. Nested-root, linked-worktree, `commondir`, relocated-common-directory and
   external-gitdir layouts are detected but explicitly unsupported.
2. Commit comparison between arbitrary refs/branches is not implemented in Phase 8.1; only bounded
   recent history is exposed.
3. `working` diff before the first commit is unavailable; use staged or untracked scope.
4. Copy detection is limited to what Git reports in status; aggressive `--find-copies-harder` is not
   used.
5. Diff styling is line-based, not full syntax-highlighted diff highlighting.
6. The frontend changes list requests up to 200 files and does not yet expose manual pagination.
7. History changed-file summaries are capped at 50 paths per commit.
8. Git read-only commands may still refresh index metadata; source files are never modified.
9. The UI does not yet show change impact or AI review; those are Phase 8.2/8.3 objectives.
10. No review report export in Phase 8.1.
11. Git must be installed and available to the backend process.
