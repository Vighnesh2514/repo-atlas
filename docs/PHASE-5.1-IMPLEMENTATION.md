# Phase 5.1 — Source Retrieval and Search

**Date:** 10 November 2026
**Result:** complete — repository-scoped filename, path, AST-symbol and FTS5 source search plus a
validated evidence reader. No LLM, embeddings, vector store or network access was added.
**Supersedes:** none. Phase 0–4 behaviour is preserved; the Phase 2 file-search contract continues
through the default `type=auto` mode.

---

## 1. Audit performed before coding

| Area | Finding | Decision |
| --- | --- | --- |
| Schema | `code_chunks` + `code_chunks_fts` (external content, BM25) and insert/delete/update triggers already existed in migration `0001_init.sql` | **Reuse; no migration** |
| Chunk population | The table existed but was never written | Populate during the parse phase |
| Symbol index | `symbols` with `(repo_id, name)` and `(repo_id, qualname)` indexes | Reuse for symbol search — no duplicate index |
| File metadata | `files` stores `rel_path`, `name`, `language`, `size_bytes`, `mtime_ns`, `parse_status`, `skip_reason` | Reuse for filename/path search and staleness |
| Source access | `resolve_within_root` realpaths and enforces the repository boundary; `read_file` caps size and rejects binaries | Reuse the resolver and mirror `read_file` checks |
| Secret rules | `is_secret_file`, `is_secret_dir`, `looks_like_secret_text` exist; content guard covered only a 16 KiB head | Add a full-text `contains_secret_patterns` for chunking |
| Indexing | Full structural rescan + full re-parse; file-row deletion cascades symbols, edges and chunks | Keep full reparse; chunk writes are idempotent |
| Transactions | Per-file `SAVEPOINT` with rollback isolation | Chunk writes live inside the same savepoint |
| Risks identified | FTS injection through operators; long snippets; absolute-path leakage; stale/deleted files; secret text in stored chunks | Addressed below |

---

## 2. Files

### Created

| File | Purpose |
| --- | --- |
| `apps/api/app/indexer/chunks.py` | Source decoding, 12-line windowing, `index_code_chunks` |
| `apps/api/app/services/search.py` | Search modes, ranking, materialisation, staleness, evidence reader |
| `apps/api/app/api/v1/search.py` | Search + evidence endpoints and response schemas |
| `apps/api/tests/test_search_api.py` | 24 retrieval tests |
| `docs/PHASE-5.1-IMPLEMENTATION.md` | This record |

### Modified

| File | Change |
| --- | --- |
| `apps/api/app/core/security.py` | `contains_secret_patterns(text)`; `looks_like_secret_text` delegates to it |
| `apps/api/app/indexer/intelligence.py` | Chunk indexing after parsing; `chunks` statistic |
| `apps/api/app/indexer/service.py` | Log the chunk count in the run summary |
| `apps/api/app/api/v1/repos.py` | Removed the superseded name/path-only search route (now in `search.py`) |
| `apps/api/app/api/router.py` | Register the search router |
| `README.md`, `docs/ARCHITECTURE.md`, `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/DEVELOPMENT_PLAN.md` | Documentation |

No frontend component changes were required: the explorer's existing file search continues to call
the same URL and read the same fields.

---

## 3. Database changes

**None.** No migration was added.

- `code_chunks` is populated during parsing with `repo_id`, `file_id`, `symbol_id=NULL`,
  `start_line`, `end_line`, `text`, `token_estimate`, `chunk_hash`.
- Existing FTS triggers keep `code_chunks_fts` synchronised.
- Windows are **12 lines** with **3-line overlap**, capped at **600 chunks/file** and
  **4,000 characters/chunk**; the file-size cap (1 MiB) bounds memory.
- Each file's chunks are deleted before re-inserting, and file deletion cascades chunks, so repeated
  scans never duplicate rows.
- Files whose full text matches a credential pattern are not chunked at all.

---

## 4. Search architecture

```
q ──▶ type
      ├─ auto      files.name OR files.rel_path (Phase 2 compatible, one hit per file)
      ├─ filename  files.name
      ├─ path      files.rel_path
      ├─ symbol    symbols.name / symbols.qualname
      ├─ code      code_chunks_fts MATCH … ORDER BY bm25
      └─ all       merge every mode, dedupe, deterministic rank
```

- **Filters:** `language` (case-insensitive, `unknown` = `language IS NULL`), `directory`
  (repository-relative prefix; `.` means root only). Both are applied inside SQL.
- **Snippets:** code hits reuse the stored chunk text; filename/path/symbol hits read a bounded
  range through the validated reader. Symbol spans come from the AST, so start/end lines are exact.
- **Staleness:** stored `size_bytes`/`mtime_ns` are compared with the current file. Deleted files are
  marked stale and evidence returns 404; modified files return current text with `stale=true`.
- **Determinism:** ties break on match type, path, line and result ID.

### Ranking strategy

| Match | Score | Explanation |
| --- | --- | --- |
| Filename exact / prefix / contains | 1.00 / 0.90 / 0.80 | Longest-prefix-style ordering, then shorter names |
| Path exact / prefix / contains | 0.75 / 0.70 / 0.60 | Supports directory-oriented queries |
| Symbol exact / prefix / qualified-prefix / contains | 0.95 / 0.85 / 0.75 / 0.65 | Exact AST name ranks above members |
| Code | `1 / (1 + |bm25|)` | SQLite FTS5 BM25; lower BM25 is better |

`type=all` sorts by score descending, then match type, path, line and ID. It fetches at most 200
hits per mode and returns at most 200 merged results, reporting `limited` and `total_is_exact=false`
when a cap was reached.

### FTS safety

The user query is reduced to alphanumeric tokens; each token is quoted and prefix-matched
(`"token"*`), or joined into a quoted phrase when the user supplies surrounding double quotes.
Quoting prevents `AND`/`OR`/`NOT`/`NEAR` from being parsed as operators. All SQL values are bound
parameters; `LIKE` input escapes `\`, `%` and `_`.

---

## 5. API contracts (under `/api/v1`)

### `GET /repos/{repo_id}/search`

| Parameter | Type | Rules |
| --- | --- | --- |
| `q` | string | required, 1–200 chars |
| `type` | enum | `auto` (default), `all`, `filename`, `path`, `symbol`, `code` |
| `language` | string | optional, ≤ 40 chars; case-insensitive |
| `directory` | string | optional, ≤ 4096; relative, no traversal/absolute |
| `page` | int | ≥ 1, default 1 |
| `page_size` | int | 1–50, default 20 |
| `limit` | int | 1–50, legacy alias used when `page_size` is absent |

```json
{
  "repo_id": 1,
  "generation": 4,
  "query": "GraphFilters",
  "type": "code",
  "filters": { "language": "python", "directory": "apps/api" },
  "page": 1,
  "page_size": 20,
  "total": 6,
  "total_is_exact": true,
  "limited": false,
  "has_more": false,
  "results": [
    {
      "id": "chunk:1284",
      "repo_id": 1,
      "file_id": 62,
      "path": "apps/api/app/analysis/graph.py",
      "name": "graph.py",
      "language": "python",
      "size_bytes": 16422,
      "match_type": "code",
      "symbol": null,
      "line": 226,
      "start_line": 226,
      "end_line": 237,
      "snippet": "...",
      "score": 0.14364,
      "ranking": "SQLite FTS5 BM25 (-5.9613; lower is better)",
      "stale": false
    }
  ]
}
```

Symbol results add `symbol: {id, name, qualname, kind}`. Result IDs are `file:<id>:name`,
`file:<id>:path`, `symbol:<id>` and `chunk:<id>` — stable while the index generation is unchanged.

### `GET /repos/{repo_id}/evidence`

| Parameter | Type | Rules |
| --- | --- | --- |
| `path` | string | required, repository-relative |
| `start_line` | int | ≥ 1, default 1 |
| `end_line` | int | optional; at most 500 lines from `start_line` |

Response fields: `repo_id`, `generation`, `file_id`, `path`, `name`, `language`, `size_bytes`,
`line_count`, `start_line`, `end_line`, `truncated`, `stale`, `current_size_bytes`,
`current_mtime_ns`, `lines: [{number, text}]`, `content`.

Errors: 400 invalid range/traversal, 403 sensitive range or permission, 404 unknown
repository/file/deleted file, 413 oversized, 415 binary, 422 validation.

---

## 6. Security verification

| Check | Result |
| --- | --- |
| Repository isolation | Two repositories searched independently; a path from B returns 404 under A |
| Traversal | `..`, `..\\`, absolute and drive-prefixed paths return 400 |
| Symlink/junction escape | `read_source_range` rejects a junction pointing outside the root |
| Secret names | `.env`, `*.key`, credential names never enter the index |
| Secret content | A harmless-named file containing a private-key pattern is not chunked; code search returns 0 |
| Sensitive evidence | A range whose selected lines match a credential pattern returns 403 |
| Binary | Binary files are excluded by the scanner; a previously indexed file that becomes binary returns 415 |
| Absolute paths | Response bodies contain relative paths only (asserted in tests) |
| SQL injection | Bound parameters; `LIKE` wildcards escaped; FTS operators quoted |
| Size limits | 1 MiB read cap applied while reading; 4,000-char chunks; 1,600-char snippets; 500-line evidence |
| Network | No outbound requests in any new code path |

---

## 7. Indexing integration

- Chunking runs inside the existing per-file `SAVEPOINT` immediately after a successful parse.
- New/modified files get fresh chunks; deleted files cascade-delete theirs.
- Failed parses roll back the savepoint, so no partial chunk set remains.
- Repeated scans keep the chunk count constant (verified: 1,984 before and after a rescan).
- Parse failures remain isolated per file and are surfaced by the intelligence API.

---

## 8. Performance (this machine, Windows 11, 8 GB RAM)

Real repository: 175 stored files, 140 parsed source files.

| Metric | Value |
| --- | --- |
| Chunks indexed | 1,984 (FTS row count matches) |
| Full rescan (structure + parse + chunks) | **3.25 s** |
| Symbol query (`build_repository_graph`) | **41 ms** |
| Code queries (common terms) | **27–79 ms** |
| `type=all` merged query | bounded to 200 results; reports truncation |
| Evidence (40 lines) | **51 ms** |
| Uvicorn worker memory | ~79 MB working set |

---

## 9. Known limitations

1. **FTS5 is token-based.** "Exact text" is an exact token phrase (`"apply discount"` matches
   `apply_discount`), not a byte-for-byte substring. Punctuation and underscores are separators.
2. **Chunks overlap by three lines**, so adjacent code results can describe the same region.
3. **Only parsed code files are chunked.** Markdown/YAML/JSON are searchable by filename and path but
   not by content; this keeps the index limited to supported languages.
4. **Staleness uses size + mtime.** A modification that preserves both is not detected.
5. **Secret detection remains pattern-based.** A file matching a pattern is excluded from the code
   index entirely; a credential outside the known patterns is not detected.
6. **Evidence is range-checked, not whole-file-redacted.** A non-matching range of a file that
   contains a secret elsewhere can be read, because the selected lines themselves are checked.
7. **All-mode totals are capped at 200**, so `total_is_exact` can be false; use a specific type or
   filters for exhaustive paging.
8. **`auto` mode is a compatibility mode**, not a ranking of every mode; use `type=all` or a
   specific type for retrieval work.
9. **Symbol search matches qualified names**, so querying a class also returns its members (ranked
   below the exact class).
10. **No incremental parsing.** Every scan re-parses supported files and rewrites chunks; this is
    acceptable at the current scale but is the next scaling bottleneck.
11. **Chunk caps.** At most 600 chunks (≈5,400 lines) per file and 4,000 characters per chunk are
    indexed; content beyond those caps is searchable by symbol/path but not by code text, and a very
    long line is truncated inside its chunk.

---

## 10. Verification summary

- **Backend:** 173 tests passed (149 pre-existing + 24 retrieval).
- **Frontend regression:** 55 tests passed (11 files).
- **Lint / TypeScript / production build:** clean (recorded in the final report).
- **Real repository:** filename, path, symbol, code, phrase, multi-keyword, filtered and paginated
  queries verified over HTTP; line ranges matched the source; `.env`, `*.key`, secret-shaped and
  binary content did not appear; repeated scans produced no duplicate chunks.
