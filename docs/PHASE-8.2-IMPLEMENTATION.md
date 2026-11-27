# Phase 8.2 — Change Impact Analysis

**Status:** complete (27 November 2026)
**Prerequisite:** Phases 1–8.1 at `71bb309`
**Scope:** changed symbols, reverse dependency impact, dependency chains, test suggestions and
index-freshness reporting for the current Git change set

Phase 8.2 adds a change impact report to the existing `/changes` workspace. It reuses Phase 8.1 Git
inspection, Phase 3 Tree-sitter symbols/imports and Phase 7 reverse dependency analysis. It does not
execute tests, does not call an AI provider and does not create a new dependency graph.

No database migration, dependency or heavyweight infrastructure was added.

---

## 1. Features

- Current staged, unstaged and untracked Git changes as the analysis input.
- Added, modified, deleted, renamed and copied file handling; rename `old_path` is preserved.
- Tree-sitter symbol comparison between the working tree and `HEAD` where available.
- Added, modified, deleted and heuristically renamed symbols.
- Duplicate symbol-name reporting without inventing bindings.
- Direct and transitive reverse-import impact from every changed file that exists in the index.
- Shortest dependency chains and verified-versus-estimated import confidence.
- Discovered test suggestions backed by reverse imports, plus separately labelled path/name
  heuristics.
- Explicit `current`, `partially_current`, `stale` and `unavailable` freshness states.
- Per-file stale components (`ast`, `symbols`, `dependency_graph`) and a re-index recommendation.
- Bounded changed files, symbols, seeds, traversal, chains, tests and freshness verification.
- UI freshness banner, summary cards, changed files/symbols, direct/transitive dependents,
  dependency chains, suggested tests, cycle groups and limitations.
- Links to source, the existing Impact workspace and the Architecture workspace.

---

## 2. Backend architecture

New files:

```text
apps/api/app/analysis/change_impact.py   change set + symbols + impact aggregation
apps/api/app/analysis/freshness.py       index-vs-working-tree freshness detection
apps/api/app/git/source.py               bounded HEAD/worktree source reads
apps/api/app/api/v1/change_impact.py     repository-scoped API and response models
apps/api/tests/test_change_impact_api.py API and security regression tests
```

Reused:

```text
app/git/changes.py       Phase 8.1 status parser and changed-file model
app/git/repository.py    exact-root metadata isolation and revalidation
app/git/runner.py        hardened, bounded Git subprocess execution
app/analysis/impact.py   Phase 7 reverse BFS, chains, cycles, scores and test candidates
app/analysis/graph_cache.py
app/parsers/engine.py    Tree-sitter parsing
app/indexer/filters.py   language, binary and test path heuristics
```

The report is computed on demand and is not stored in SQLite. `repos.index_generation` is captured
and re-checked after the analysis so a concurrent re-index cannot be silently presented as current.

---

## 3. API

```text
GET /api/v1/repos/{repo_id}/change-impact
    depth=5
    max_nodes=300
    max_edges=800
    max_changed_files=200
```

The endpoint:

1. looks up the repository;
2. runs the Phase 8.1 exact-root Git inspection and metadata isolation;
3. reads the current status through `read_status`;
4. detects freshness;
5. analyses changed symbols;
6. runs Phase 7 impact for indexed changed-file seeds;
7. aggregates dependents, chains, tests and bounds.

Response sections:

- `git`: branch, HEAD, detached/empty state and base revision (`HEAD` or `null`).
- `freshness`: state, checked files, stale files/components, scan state, re-index recommendation.
- `changed_files`: change metadata and per-file symbol analysis.
- `direct_dependents`, `indirect_dependents`: merged Phase 7 nodes with `impacted_by`, `confidence`,
  `changed_file` and `evidence`.
- `dependency_chains`: seed → dependent chains with depth and confidence.
- `suggested_tests`: `discovered` or `heuristic` evidence with reasons.
- `cycle_groups`: static dependency cycles.
- `summary`, `meta`, `limitations`: counts, partial/truncation metadata and safe explanations.

Error behavior:

- non-Git, nested-root, unavailable Git and unsafe metadata return the existing normalized Git errors;
- an unindexed repository still returns changed files/symbols with `freshness.state = unavailable`;
- no source content or absolute filesystem path is returned.

---

## 4. Data flow

```text
Git status (Phase 8.1)
  → changed file set (bounded)
  → HEAD/worktree source reads (bounded, repository-relative)
  → Tree-sitter parse each side
  → symbol diff (added/modified/deleted/renamed)
  → index freshness (stat/hash + changed paths)
  → Phase 7 reverse impact for indexed seeds
  → merge dependents by file ID and shortest chain
  → discovered tests + heuristic path/name tests
  → bounded report
```

Deleted files use their old path for the HEAD side and the index seed. Renamed files use `old_path`
for the HEAD side and may seed both the old and new indexed paths. Untracked/added files have no base
side and are reported as added symbols. Files that are unsupported, binary, sensitive or oversized
return an explicit symbol-analysis reason instead of guessed symbols.

---

## 5. Symbol comparison rules

- Symbols come only from the existing Tree-sitter adapters.
- Matching is by qualified name and kind, with deterministic occurrence ordering.
- A matched symbol is modified when its normalized declaration/body fingerprint or signature changes.
- Rename detection is conservative: one-to-one identical normalized bodies with different names and
  the same kind. Ambiguous duplicates are reported as added/deleted instead of guessed.
- Duplicate names are marked `ambiguous`.
- If either expected side cannot be parsed, the comparison is `partial` and no one-sided diff is
  invented.
- If both sides are unavailable, the comparison is `unavailable`.
- Symbol and line counts are never fabricated.

---

## 6. Freshness strategy

`detect_freshness` compares the successful index snapshot with the current working tree:

- `unavailable`: no successful index (`status` not ready/indexing, no `last_indexed_at`, generation 0).
- `stale`: a re-index is running/queued, the repository status is `indexing`, more than 50 indexed
  files differ, or verification was truncated.
- `current`: all indexed content was content-hashed and matched, and no scan is in progress.
- `partially_current`: at least one indexed file differs, a supported changed file is not indexed,
  or the bounded content-hash budget prevented full verification (`content_verified=false`).

Checks:

- stat comparisons for up to 20,000 indexed files;
- SHA-256 content checks for **every changed indexed file**, regardless of size or mtime;
- SHA-256 content checks for **all indexed files** when the repository fits a 16 MiB / 5,000-file
  bounded hashing budget;
- deleted/moved indexed paths;
- changed supported files that are absent from the index;
- post-analysis freshness re-run, then a generation re-check.

When the hashing budget is exceeded, the state is `partially_current` with `content_verified=false`
and the report is not claimed as current. A missing stored content hash, a hash mismatch, or an
unreadable file is reported as a stale/incomplete verification rather than silently accepted.
`summary.impact_verified` is true only when freshness is `current`, content verification is complete,
and no partial/truncation condition applies.

---

## 7. Security decisions

- Reuses the Phase 8.1 Git runner, sanitized environment, timeout/output bounds and metadata
  revalidation.
- Reuses `resolve_within_root` for working-tree reads and normalized repository-relative paths for
  `git show HEAD:<path>`.
- Rejects traversal, absolute paths, drive prefixes and NUL bytes through the existing Git path
  validator.
- Reads HEAD/worktree source only for changed supported files; bytes are parsed in memory and never
  returned.
- Sensitive filenames are skipped for both the current and old rename path; binary files are skipped.
  Full bounded source content is also checked with the existing credential-pattern scanner before
  parsing, so credential-shaped changed source is not processed for symbols.
- No shell, no request-controlled executable, no test execution, no AI/network call.
- Bounded processing: 200 changed files, 100 symbols/file, 20 impact seeds, 10 depth, 300 nodes,
  800 edges, 100 chains, 100 tests, 20,000 freshness files and 500 content hashes.
- Absolute repository paths, Git stderr and source content are not returned.

---

## 8. Tests

Backend `tests/test_change_impact_api.py` covers:

- modified symbol detection plus direct/transitive impact and dependency chains;
- a current index after re-scan with `impact_verified = true`;
- added, deleted and renamed files, including symbol rename detection;
- untracked files and an empty repository;
- unavailable and stale freshness states;
- same-size content change with a restored mtime (including when Git status itself misses it);
- missing stored content hash and hash mismatch;
- bounded content hashing that must report `partially_current` instead of `current`;
- filesystem changes made while analysis is running;
- cycles and duplicate symbol names;
- truncated/partial results;
- repository metadata isolation;
- unusual/malicious filenames and absolute-path absence;
- HEAD source path traversal rejection;
- renamed secret files not being parsed;
- credential-shaped source content not being parsed.

Frontend `tests/changes.test.tsx` covers the impact panel in the `/changes` workspace, and
`tests/change-impact-client.test.ts` covers the 30-second client timeout.

Final verification (27 November 2026):

```text
Python compileall:        exit 0
Backend full suite:       361 passed
Frontend full suite:      16 files, 87 tests passed
TypeScript (tsc --noEmit): exit 0
ESLint:                   exit 0
Production build:         exit 0
git diff --check:         exit 0
```

---

## 9. Known limitations

1. Full-content verification is bounded to 16 MiB / 5,000 indexed files per request. Larger
   repositories are reported `partially_current` rather than claimed current; changed files are still
   hashed first and always verified.
2. Freshness verification is bounded; a truncated check produces `partially_current` rather than an
   unqualified current claim.
3. Symbol rename detection is a conservative body-fingerprint heuristic; ambiguous cases become
   added/deleted.
4. Changed files absent from the index have no dependency impact; they still receive file/symbol
   analysis.
5. Dependency impact is file-level. Symbol-name matches reuse Phase 7 import-name heuristics and are
   not a call graph or binding proof.
6. Test suggestions are discovery heuristics. No test is executed and no pass/fail result is claimed.
7. Git changes are compared with `HEAD`; there is no arbitrary commit/branch comparison yet.
8. There is no automatic background impact recomputation; the user runs the analysis after changes or
   re-indexing.
9. A local process that mutates the working tree while a request runs can still race the freshness
   check and Git reads. Results are labelled partial/stale where detectable, but no OS-level lock is
   held.
