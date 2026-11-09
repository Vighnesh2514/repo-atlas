# Phase 2 — Implementation Record

**Date:** 9 November 2026
**Result:** complete — repository import, scanning, tree, search and source viewing work end to end.
**Supersedes:** none. Phase 0/1 decisions are preserved except where noted in §7.

---

## 1. What was built

### Backend

| Area | Files |
| --- | --- |
| Repository endpoints | `app/api/v1/repos.py` |
| Folder-picker endpoints | `app/api/v1/browse.py` |
| Repository service (CRUD, tree, search, read) | `app/services/repos.py` |
| Request-scoped DB dependency | `app/db/session.py` |
| Path validation/containment | `app/core/paths.py` |
| Secret filename/content detection | `app/core/security.py` |
| Exclusion, binary and language rules | `app/indexer/filters.py` |
| Streaming scanner | `app/indexer/scanner.py` |
| Scan orchestration + progress | `app/indexer/service.py` |
| Migration 0002 | `app/db/migrations/0002_repository_explorer.sql` |
| Tests (+67 over Phase 1) | `tests/{test_repositories_api,test_scan_api,test_scanner,test_paths,test_browse_api,test_migration_upgrade}.py` |

### Frontend

| Area | Files |
| --- | --- |
| Import form + folder picker | `components/repositories/{import-form,directory-picker}.tsx` |
| Repository list/cards | `components/repositories/{repositories-view,repository-card,repository-status}.tsx` |
| Explorer workspace | `components/explorer/{explorer-view,file-tree,file-search}.tsx` |
| Source viewer | `components/code/code-viewer.tsx` |
| Dashboard metrics / recent / import CTA | `components/dashboard/{workspace-metrics,recent-repositories,import-cta}.tsx` |
| Typed client + validation | `lib/api/repos.ts`, `lib/hooks/use-repositories.ts`, `lib/format.ts` |
| Pages | `app/repositories/page.tsx`, `app/explorer/page.tsx`, updated `app/page.tsx` |
| Tests (+15 over Phase 1) | `tests/{repositories,explorer,code-viewer,directory-picker}.test.tsx` |

---

## 2. Database changes (migration 0002)

Additive only; Phase 1 data is preserved (asserted by `test_0002_upgrades_existing_database_in_place`).

**`directories` (new)** — `id`, `repo_id`, `rel_path` (root = `''`), `parent_path`, `name`, `depth`,
`file_count`, `child_dir_count`, unique `(repo_id, rel_path)`.
Storing directories explicitly makes empty folders visible and keeps child lookups O(children)
instead of scanning every descendant path.

**`repos`** — added `file_count`, `directory_count`, `supported_file_count`, `total_size_bytes`.
**`files`** — added `skip_reason` (`'unsupported' | 'too_large' | NULL`).
**`index_runs`** — added `directories_seen`, `skipped_directories`, `skipped_files`, `truncated`.

Indexes: `idx_files_name (repo_id, name)`, `idx_dirs_parent (repo_id, parent_path)`.

---

## 3. API surface (all under `/api/v1`)

| Method | Path | Notes |
| --- | --- | --- |
| POST | `/repos` | 201; `400 invalid_path` / `404 path_not_found` / `400 not_a_directory` / `403 permission_denied` / `400 network_path_unsupported` / `409 repository_exists` |
| GET | `/repos` | `{repositories, total}` |
| GET | `/repos/{id}` | counts + status |
| DELETE | `/repos/{id}` | 204; cascades index data; never deletes disk files |
| POST | `/repos/{id}/scan` | 202 `{run_id, status}`; `409 scan_in_progress` |
| GET | `/repos/{id}/scan` | `{run}` or `{run: null}` with live counters |
| GET | `/repos/{id}/tree?path=` | one level; 404 `directory_not_found`; 400 `path_traversal` |
| GET | `/repos/{id}/file?path=` | 404 `file_not_found`, 413 `file_too_large`, 415 `binary_file`, 403 `sensitive_file`, 400 `path_outside_repository` |
| GET | `/repos/{id}/search?q=&limit=` | substring match on name/path, LIKE-escaped, max 20 |
| GET | `/fs/roots` | drives + home |
| GET | `/fs/directories?path=` | folder names only, no file contents |

---

## 4. Security protections

- All paths are validated (absolute for imports, relative for file/tree) and resolved; containment is
  checked with `commonpath` after `realpath`, so symlink/junction escapes fail
  (`path_outside_repository`).
- Symlinks and Windows junctions are **never followed** during scanning or browsing — they are counted
  and skipped. Verified with a real junction (see §6).
- UNC paths and mapped network drives are rejected (`network_path_unsupported`).
- Filename deny-list (`.env*`, private keys, credential stores, `.ssh`/`.aws`/`.gnupg`/`.terraform`)
  prevents indexing; content that looks like a private key or provider token is refused at read time
  (`sensitive_file`).
- Build/vendor folders (`node_modules`, `.git`, `.venv`, `dist`, `build`, `.next`, `coverage`, …) are
  excluded by default; more can be added through `REPO_ATLAS_EXCLUDE_DIRS`.
- Binary detection: known extensions plus an 8 KiB NUL/control-byte sniff. Binaries are never stored.
- Limits: 1 MiB read ceiling, 50k files, depth 32, 500-entry folder listings. Reads are capped during
  the read itself (no `stat`-only trust).
- The target repository is never written to. Deletion removes only RepoAtlas metadata.

---

## 5. Gate results (measured)

| # | Gate | Result |
| --- | --- | --- |
| 1 | Backend tests | ✅ **91 passed** in 6.9 s |
| 2 | Frontend tests | ✅ **29 passed** (8 files) in 13.4 s |
| 3 | Lint | ✅ clean |
| 4 | Type-check | ✅ clean |
| 5 | Production build | ✅ compiled, 9 routes |
| 6 | Import + scan (real repo) | ✅ `C:\dev\repo-atlas`: **128 files, 47 dirs seen, 97 supported, 5 skipped** |
| 7 | Tree API | ✅ 9 root entries, no self-listing, secrets/build output absent |
| 8 | File read | ✅ `README.md` 164 lines |
| 9 | Search | ✅ `main` → `apps/api/app/main.py` |
| 10 | Browser UI | ✅ repository card "Ready", tree, viewer content, line numbers, **0 console errors** |
| 11 | Browser search → file | ✅ clicked result navigated to `?repo=1&path=apps%2Fapi%2Fapp%2Fmain.py` and rendered Python |
| 12 | Phase 1 regression | ✅ health contract, dashboard, proxy, error envelopes unchanged |

---

## 6. Bugs found and fixed during verification

Both were caught by end-to-end runs, not by the first test pass:

1. **SQLite thread affinity (production crash).** FastAPI may run a sync endpoint and its dependency
   cleanup on different threadpool workers. Default `check_same_thread=True` produced 500s for tree
   and file reads under Uvicorn while tests passed. Fixed with `check_same_thread=False`; connection is
   per-request and never shared concurrently. Regression test added.
2. **Root directory listed as its own child.** The root row has `rel_path = parent_path = ''`, so the
   root-level query matched it. Fixed by excluding `rel_path = ''`; regression assertion added.

Robustness added after review: startup now marks orphaned `queued`/`running` scans as failed and sets
their repository to `error`, so a restart mid-scan cannot leave a permanently "Scanning" card.

---

## 7. Deviations from the Phase 0 plan

1. **Full rescan, not incremental.** Phase 0 planned hash-based incremental indexing for Phase 2/3;
   scanning is cheap at this scale and correctness was prioritised. Incremental indexing remains
   Phase 3 work (the `content_hash` column is ready).
2. **Background scan thread + polling** instead of a synchronous request. This uses the existing
   `index_runs` table, gives real progress counters, and keeps requests fast.
3. **`directories` table added.** Phase 0 derived the tree from `files` alone; that cannot represent
   empty folders and requires descendant scans. The table is additive and documented.
4. **`/fs/roots` + `/fs/directories` added.** A browser cannot reveal a real absolute path from a
   file picker, so the folder picker is server-side and limited to directory names (no contents).
5. **Binaries and generated files are not stored at all**, per the brief's "exclude" wording. The
   `is_binary`/`is_generated` columns remain for future use.
6. **Oversized files are stored as metadata** (visible in the tree) but their content read returns 413.
   `skip_reason='too_large'` makes this explicit in the UI.
7. **`prism-react-renderer` added** (2.4.1) — about 3 small packages, token-based, no
   `dangerouslySetInnerHTML`, and no heavyweight editor runtime.
8. **API version stays `0.1.0`.** Changing it would break the Phase 1 health contract for no user
   benefit; version bumps belong to a release boundary.

---

## 8. Performance observations

- Uvicorn (real process): **56.7 MB** working set; venv launcher 4 MB.
- Next.js production server: **53.5 MB** working set.
- Scanning this repository (128 files, 47 directories) completed inside the first 300 ms poll; the
  scanner streams and batches 200 rows per insert, never loading the tree into memory.
- One directory level is fetched per tree request; the folder picker caps at 500 entries.

---

## 9. Known limitations

- **No incremental scan or filesystem watcher.** Rescan is manual; unchanged files are re-read.
- **No scan cancellation.** A very large repository must be waited out (or the server restarted, which
  now marks the run failed).
- **Symlinked content is never indexed**, even when the target is inside the repository. This is a
  deliberate safety trade-off.
- **File content is decoded as UTF-8, falling back to latin-1.** Other encodings render best-effort.
- **Secret detection is heuristic** and filename/content based; unusual credential formats can slip
  through. It is not a full secret scanner.
- **Search is file-name/path only** (max 20 results), not code-content search — that is Phase 6.
- **Line endings are returned as stored.** Windows CRLF files display correctly; the viewer normalises
  CRLF for rendering, and Prism may show a trailing blank line for files ending in a newline.
- **Directory count excludes the repository root**; the tree internally has a root row.
- **`/fs/*` reveals directory names across local drives.** Acceptable for a single-user loopback tool;
  it returns no file contents, but it is a broader surface than the repository endpoints.
- **Windows long paths** beyond 260 characters depend on `core.longpaths`; not exercised by tests.
- **No authentication.** The app binds to `127.0.0.1` only.
