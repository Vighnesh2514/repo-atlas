# RepoAtlas — Architecture

**Version:** 1.0 (MVP, Phase 0 baseline)
**Companion docs:** [PRD](PRD.md) · [Database](DATABASE.md) · [Security](SECURITY.md) · [Plan](DEVELOPMENT_PLAN.md)

---

## 1. System overview

RepoAtlas is **one local application made of two processes**:

```
┌──────────────────────────────┐        HTTP (localhost only)         ┌──────────────────────────────┐
│  Next.js frontend (:3000)    │ ──────────────────────────────────▶ │  FastAPI backend (:8000)     │
│  React 19 + React Flow       │ ◀────────────────────────────────── │  Tree-sitter, NetworkX       │
│  UI state only               │        JSON / SSE                    │  SQLite state                │
└──────────────────────────────┘                                      └───────────────┬──────────────┘
                                                                                      │ read-only
                                                                        ┌─────────────▼─────────────┐
                                                                        │  Target repository on disk │
                                                                        └───────────────────────────┘
```

**The frontend is a thin client.** It never touches the filesystem, never parses code, and holds no
secrets. All privileged work — path validation, file reading, parsing, graph analytics, AI calls —
happens in the backend, where it can be validated in one place.

Next.js acts as a **same-origin proxy** for `/api/*` → FastAPI (ADR-3), so the browser only ever
talks to one origin, cookies/CSRF stay simple, and no CORS configuration is needed.

---

## 2. Components

### 2.1 Frontend (`apps/web`)

| Area | Responsibility |
| --- | --- |
| `app/` | App Router routes: `/` (dashboard), `/repositories`, `/changes`, `/explorer`, `/architecture`, `/impact`, `/assistant`, `/settings` |
| `components/tree/` | Virtualized, lazily loaded file tree |
| `components/code/` | Read-only code viewer with line anchors and highlighting |
| `components/changes/` | Git status header, changed-file list, unified diff viewer, recent commits, change impact report and grounded AI review panel |
| `components/architecture/` | React Flow canvas, file nodes, graph details, statistics panel |
| `components/impact/` | Impact controls, bounded React Flow subgraph, dependent/test lists and score details |
| `components/assistant/` | Conversation surface, answer/claim/citation renderer, preview/consent dialog |
| `components/ui/` | Design-system primitives (buttons, panels, tabs, badges, dialogs) |
| `lib/api/` | Typed fetch client; single place where endpoints are declared |
| `lib/graph/` | Layout, filtering, view-model transforms (pure, unit-testable) |

**State:** React Server Components for shell/layout, client components for the interactive
workspace. Server state via a small typed fetch wrapper + React `useSyncExternalStore`/context —
no global state library until proven necessary.

### 2.2 Backend (`apps/api`)

```
apps/api/app/
├── main.py              # FastAPI app factory, router registration, lifespan
├── api/                 # HTTP layer only: routing, validation, serialization
│   ├── v1/
│   │   ├── health.py    # liveness + identity
│   │   ├── repos.py     # import, list, scan, tree, file, delete
│   │   ├── search.py    # retrieval search + evidence (Phase 5.1)
│   │   └── browse.py    # folder picker (directory names only)
│   ├── router.py
│   └── error_handlers.py
├── core/                # config, paths, security, logging, errors, middleware
├── db/                  # connection, session dependency, migrations
├── services/            # repository CRUD, tree/search queries, file reads, evidence/context building
├── indexer/             # filters, streaming scanner, scan orchestration, chunk indexer
├── parsers/             # tree-sitter adapters per language (Phase 3)
├── analysis/            # import resolver, tsconfig, NetworkX graph + cache, impact closure
│   ├── resolver.py
│   ├── tsconfig.py
│   ├── graph.py
│   ├── graph_cache.py
│   ├── impact.py
│   ├── change_impact.py     # Phase 8.2 change set + symbols + impact aggregation
│   └── freshness.py         # index-vs-working-tree freshness detection
├── git/                 # read-only Git runner, status, changes, diff and history
│   ├── runner.py
│   ├── errors.py
│   ├── repository.py
│   ├── changes.py
│   ├── diff.py
│   ├── history.py
│   ├── source.py            # bounded HEAD/worktree reads for symbol comparison
│   └── models.py
└── ai/                  # config, consent, intent, prompting, answers, review, service, providers
    ├── config.py
    ├── consent.py
    ├── answers.py
    ├── prompting.py
    ├── review.py          # Phase 8.3 preview/execution orchestration
    ├── review_evidence.py # bounded, citation-ready review evidence
    ├── review_prompt.py   # exact review payload and hash
    ├── review_findings.py # structured output validation
    ├── review_report.py   # validated Markdown/JSON report generation
    ├── review_report_store.py # bounded in-memory report cache
    └── service.py
```

**Layering rule:** `api/` may call services; services may call `db/`, `parsers/`, `analysis/`;
`parsers/` and `analysis/` must not import FastAPI. This keeps the core testable without HTTP.

### 2.3 Indexing pipeline

```
scan ──▶ filter ──▶ classify ──▶ persist structure ──▶ parse ──▶ extract ──▶ resolve ──▶ persist intelligence ──▶ snapshot
```

| Stage | Detail |
| --- | --- |
| **scan** | Iterative `os.scandir` walk. Symlinks and Windows junctions are **never** followed; unreadable directories/folders are counted and skipped. Collects path, size, mtime, extension. |
| **filter** | Deny-lists build/vendor/secret directories; excludes secret and generated filenames; rejects known-binary extensions. Text files are streamed in batches; unknown extensions get an 8 KiB NUL/control-byte sniff. |
| **classify** | Assign a language (`javascript`, `typescript`, `tsx`, `python`). Oversized files are stored as metadata with `skip_reason='too_large'` so they remain visible in the tree but cannot be read. |
| **persist structure** | Discovery and SHA-256 hashing run in the scan thread; unchanged rows are untouched. New and modified files plus the complete directory set are written to the per-scan staging database, not the published one. |
| **parse** | `tree_sitter_language_pack.get_parser(lang)` → AST through a per-language adapter. Syntax errors produce a partial result; a parser exception marks only that file failed. |
| **extract** | Adapters emit `ParsedSymbol` and `ParsedImport` values with 1-based spans, parameters, visibility and parent indexes. |
| **resolve** | Module specifiers → repository-relative paths with status `resolved`/`unresolved`/`external`/`ambiguous`, confidence and a reason. |
| **persist intelligence** | Only staged (new and modified) files are parsed; symbols, chunks and path-based import edges are written to staging. When the file set or resolver config changes, unchanged importers' edges are replayed from stored declarations without re-reading source. |
| **publish** | One `BEGIN IMMEDIATE` transaction applies deletes, in-place updates (ids preserved), new rows, symbols, chunks, edges and directories, then recomputes aggregates, marks the run completed and increments `index_generation`. Publication is never interrupted by cancellation. |
| **index chunks** | For every parsed source file, 12-line windows (3-line overlap, 4,000-char cap) are written to `code_chunks`; FTS5 triggers update `code_chunks_fts`. Files whose content matches a credential pattern are skipped. The full-file SHA-256 is stored in the pre-existing `files.content_hash` column. |
| **snapshot** | Phase 4: build the in-memory NetworkX graph for the repo on demand from `files` + resolved `edges`, cache it by index generation, and serialise bounded filtered views. |

**Incremental rescan rule:** scans are incremental. `files.content_hash` is the SHA-256 of the raw
bytes for every readable discovered file. Unchanged files are not parsed and keep their rows;
modified files keep their ids and are re-parsed; deleted files are removed during publication;
renames are delete + new; unreadable files and truncated trees are never treated as deleted. New
rows and derived data are built in a per-scan staging database and published atomically (see
`docs/DATABASE.md` section 6).

**Concurrency:** one background thread per repository, guarded by a module-level registry so a second
scan returns `409 scan_in_progress`. Final run statistics are persisted to `index_runs`; live phase
and counter telemetry is held in memory per repository and read from
`GET /repos/{id}/scan/progress`, so it never touches the published snapshot or `index_generation`.
Tree-sitter parser objects are cached **per thread** because they are not thread-safe. SQLite writes
are serialised by one connection per scan. **No background job system** (ADR-8).
On startup, orphaned `queued`/`running` runs are marked failed so the UI cannot get stuck (ADR-13),
repositories with a snapshot return to `ready`, and leftover per-scan staging databases are swept.
The progress endpoint then falls back to the latest reconciled `index_runs` row, preserving terminal
cancelled/failed visibility after a reload or restart. A scan can be cancelled cooperatively by run id
(`POST /repos/{id}/scan/cancel`); cancellation is rejected once publication has begun, and publication
is never interrupted.

### 2.4 Code intelligence engine (Phase 3)

```
file bytes ──▶ SourceAdapter.parse ──▶ ParseResult { symbols, imports, has_syntax_errors }
                                              │
                                              ├─ ParsedSymbol: name, qualname, kind, span,
                                              │                signature, parameters, visibility,
                                              │                doc, parent index
                                              └─ ParsedImport: module, name, alias, type,
                                                               type-only, location
```

- **Adapters** are stateless and only read the AST. `python_adapter.py`,
  `javascript_adapter.py` and `typescript_adapter.py` (TS + TSX) share a `SourceAdapter` protocol and
  a thread-local parser cache.
- **Locations** are converted from 0-based/byte columns to 1-based/character columns using
  precomputed line starts.
- **Failure isolation:** `parse_source` catches parser exceptions; the pipeline adds a per-file
  `SAVEPOINT` so a persistence error rolls back only that file.
- **Limits:** 1 MiB read cap, 5,000 symbols and 2,000 imports per file; files are processed in
  200-row keyset pages so no repository-wide source is held in memory.
- **Resolution** never invents a target. `resolved` edges carry confidence `verified` for direct
  file/module matches and `estimated` for index files or tsconfig aliases. `unresolved`, `external`
  and `ambiguous` are stored as declarations with a reason. ECMAScript resolution supports relative
  paths, extension probing, `index.*`, TS ESM `.js`→`.ts` mapping, and the nearest
  `tsconfig/jsconfig` `baseUrl`/`paths`. Python resolution supports relative imports, stdlib/third-party
  classification, `src/` layouts and monorepo source roots derived from project markers and package
  parents.
- **Storage:** one `edges` row per imported symbol (file-level target), with `imported_name`,
  `import_type`, `alias`, `is_type_only`, `status`, `confidence`, `resolution` and `reason`.

### 2.4.1 Function-level call graph (Phase 9.6)

```
function body ──▶ ParsedCall { caller symbol index, callee text/name,
                               qualifier, call type, line, column }
                         │
                         ▼
staged_call_site ──▶ resolve against final symbols + explicit imports
                         │
                         ├─ resolved  → dst_file_id + dst_symbol_id
                         ├─ ambiguous → preserved, no target
                         └─ unresolved → preserved, no target
```

- **Extraction:** the Python and ECMAScript adapters walk every function body and attribute a
  `call_expression`/`new_expression` to its nearest extracted function or method. Calls in anonymous
  callbacks, object-literal methods that are not extracted as symbols, and module-level code are not
  attributed to an outer function. Parameters that shadow a name are marked dynamic.
- **Storage:** call edges reuse the existing `edges` row shape with `kind='calls'`,
  `src_symbol_id`, `dst_symbol_id`, `target_specifier`, `line`, `col`, `status`, `confidence`,
  `resolution` and `reason`. One row is kept per call site, so multiple calls between the same pair
  remain visible. Existing import/re-export edges are untouched.
- **Resolution:** same-file top-level functions/classes, `self`/`this`/`cls` methods, named/relative
  imports, aliased imports, namespace imports, imported classes and constructors, default-import
  fallbacks, and recursion. Every edge records a strategy (`same_file`, `python_module`, `relative`,
  `tsconfig_paths`, ...) and a reason. Ambiguous same-name candidates and imports that are not
  `resolved` never produce a target.
- **Conservative boundary:** dynamic dispatch, reflection, callbacks, monkey-patching, runtime
  generated functions, unsupported method receivers and external packages stay `unresolved`. An
  unresolved call is never drawn as a graph edge.
- **Incremental integration:** changed/new files are parsed normally. When a callee file changes or
  disappears, unchanged callers whose existing call edges point at it are identified in SQL and only
  their *call sites* are re-parsed (symbols/imports are not rewritten). Files whose imports were
  re-resolved, plus existing unresolved callers, are also retried. A call-only refresh does not
  delete import edges.
- **Publication:** call edges are built in the per-scan staging database using repository-relative
  path and symbol (`qualname`, `start_line`) references. Publication deletes old call edges only for
  the source files that were staged again, maps the new edges to published file/symbol ids, and
  degrades a target to unresolved if its symbol row is absent. The transaction remains atomic; a
  cancelled or failed scan publishes no call graph.
- **API:** `/functions` list/search, `/functions/{id}`, `/functions/{id}/graph` and
  `/functions/{id}/impact` expose bounded neighbourhoods and reverse-call impact with generation
  guards. Unresolved call sites are returned separately from resolved edges.
- **Assistant facts:** call questions (`who calls`, `callees`, `call graph`, `change impact`) add
  backend-computed call facts to the existing structural-context prompt. The normal evidence,
  consent and citation rules still apply.

### 2.4.2 Test impact analysis (Phase 9.7)

Test intelligence is derived from the published symbol/call graph; it is not a second dependency
engine and adds no relationship tables.

- **Discovery:** Python test files are `test_*.py`/`*_test.py`; functions named `test_*` are pytest
  candidates, and methods inside classes are classified as unittest-style candidates. JavaScript/
  TypeScript files matching `*.test.*`/`*.spec.*` are scanned for explicit `describe`/`context`/
  `suite` and `it`/`test`/`specify` declarations (including `.only`/`.skip`/`.each` forms), with
  string titles, source spans, describe nesting and detected framework imports.
- **Evidence:** each test records framework classification, confidence, reason, location and
  unresolved call count. Parameterised Python tests are recognized by naming convention but
  decorators are not interpreted.
- **Mapping:** for Python, resolved call edges from the test function seed a bounded forward BFS.
  For JavaScript/TypeScript, calls inside a test callback are resolved against the same published
  imports/symbols (because anonymous callbacks are deliberately not attributed to an enclosing
  symbol), then the same call-edge BFS continues. Relations record direct/transitive depth, function
  chain and call-site evidence.
- **Cache:** one catalog per `(database, repo_id, index_generation)`, invalidated automatically by
  publication generation and explicitly on repository deletion. The catalog is derived on demand and
  never published as data.
- **Impact:** reverse mapping from functions to tests is precomputed within the catalog. Multi-
  function impact deduplicates tests by id, ranks direct/shortest first, reports uncovered functions
  and computes deterministic risk from resolved callers, transitive callers, affected tests and
  unresolved call sites. No score is presented as a defect probability.
- **Git integration:** existing change-impact symbol comparison supplies changed functions. Current
  symbols are matched by path/qualname/span; deleted functions are reported as
  `INSUFFICIENT_EVIDENCE` rather than invented. The response preserves existing freshness and
  generation semantics.
- **Safety:** no test source is executed, no test command is run, and no non-test source is read for
  mapping. Static potential coverage is always labelled as such.

### 2.4.3 Runtime coverage evidence (Phase 9.8)

Coverage is imported evidence, not a second dependency engine.

- **Formats:** coverage.py/Cobertura-compatible XML and LCOV. XML DTD/entity declarations are
  rejected; every report is UTF-8, size-capped (5 MiB) and record-capped. LCOV parses `SF`, `DA`,
  `BRF`, `BRH` and record boundaries; malformed records become warnings unless no usable records
  remain.
- **Path safety:** report paths are normalized to POSIX form. Absolute paths are accepted only when
  they resolve inside the registered repository; traversal, external absolute paths and ambiguous
  suffixes become unmatched labels. No filesystem read is performed for an unmatched report path.
  The API never returns the raw external absolute path.
- **Persistence:** migration `0005` stores reports, matched/unmatched file summaries, matched line
  evidence and function coverage snapshots. One report is active per repository; older reports are
  retained and remain selectable. Imports are atomic and never touch source files.
- **Source mapping:** only reported executable lines are used. Lines are assigned to the most specific
  enclosing function/method span; parent functions do not claim lines inside nested functions.
  Function status is COVERED, PARTIALLY_COVERED, UNCOVERED or NO_EVIDENCE. Unmatched files are
  INSUFFICIENT_EVIDENCE/unmatched, never inferred from filename.
- **Freshness:** CURRENT requires matching generation, matched content hashes and comparable Git
  revision; generation/hash/revision changes yield STALE, unmatched report files yield
  PARTIALLY_MATCHED, and unavailable revisions yield UNKNOWN_REVISION. Recent import time alone never
  means current.
- **Impact:** coverage-aware impact reuses Phase 9.7 static test impact, adds runtime status/freshness
  per function and adjusts deterministic risk: current uncovered/partial coverage raises a LOW
  result to MEDIUM; stale/missing evidence adds uncertainty but is not blindly treated as either good
  or bad; HIGH call-impact rules remain in force.
- **Safety:** coverage import never executes tests, npm scripts or repository commands, and aggregate
  coverage is never attributed to a specific test unless a future format actually supplies per-test
  attribution.

### 2.5 Graph model

- **Nodes:** repository files. Each carries path/extension/language, symbol/import counts, parse
  status, size, external/unresolved/ambiguous declaration counters, and computed in/out degree.
- **Edges:** resolved local imports, aggregated per ordered file pair. Each edge keeps the list of
  import declarations (module, imported symbol, type, type-only flag, line, confidence, resolution,
  reason). External, unresolved and ambiguous declarations are **not drawn**; they remain in node
  counters, detail lists and statistics.
- **Storage:** rows in `files`/`edges`; NetworkX is a **computed view**, never persisted (ADR-5).
- **Cache:** one immutable graph per `(database file, repo id, index_generation)`. A completed scan
  bumps the generation, so the next request rebuilds; repository deletion invalidates explicitly.
- **Limits:** overview defaults 150 nodes/300 edges; neighborhood defaults 50/100. Responses always
  include totals, omitted counts, effective limits and a narrowing suggestion (ADR-23).
- **Layout:** deterministic layered top-down layout computed client-side; wide layers wrap into
  rows. Cycles are grouped into one residual row. Initial view focuses the most connected file at a
  readable zoom when a full fit would be under 28%; Fit shows everything (ADR-24).

### 2.6 Source retrieval and search (Phase 5.1)

```
GET /repos/{id}/search
  type=auto      → files.name OR files.rel_path          (legacy explorer contract)
  type=filename  → files.name
  type=path      → files.rel_path
  type=symbol    → symbols.name / symbols.qualname        (Phase 3 AST index)
  type=code      → code_chunks_fts MATCH … ORDER BY bm25  (SQLite FTS5)
  type=all       → merge + deterministic ranking

GET /repos/{id}/evidence?path=&start_line=&end_line=
  files row → resolve_within_root → size/binary checks → exact lines
```

- **Index:** `code_chunks` stores `(repo_id, file_id, start_line, end_line, text, hash)` for
  parsed source files. Windows are 12 lines with 3-line overlap, capped at 600 chunks/file and
  4,000 characters/chunk. FTS5 is an external-content table kept in sync by existing triggers.
- **Secret and binary safety:** chunking refuses any file whose full text matches a credential
  pattern; the scanner already excludes secret names, binaries and generated files.
- **Snippets:** code hits use the stored chunk text; filename/path/symbol hits read a bounded range
  from disk through the validated reader. Symbol spans come from the AST, so line numbers are exact.
- **Staleness:** every stored `size_bytes`/`mtime_ns` pair is compared with the current file. Results
  carry `stale`; evidence returns the current text with `stale=true`, and deleted files return 404.
- **Determinism:** ordering falls back to path/line/ID; result IDs are `file:<id>:name`,
  `file:<id>:path`, `symbol:<id>` and `chunk:<id>`, stable within an index generation.
- **Limits:** pages are capped at 50 results; `type=all` fetches at most 200 hits per mode and
  200 merged results, reporting `limited`/`total_is_exact`.

### 2.7 Context building and evidence validation (Phase 5.2)

```
POST /repos/{id}/context
  question ──▶ Phase 5.1 search (full question + per-term recall)
           ──▶ deterministic ranking (base, coverage, type, exact, dependency)
           ──▶ deduplicate / merge overlapping chunks / preserve distinct symbols
           ──▶ read + SHA-256 each candidate file once
           ──▶ validate (hash, range, secret, binary, generation)
           ──▶ pack into explicit item / character / token / line budget
           ──▶ selected evidence + excluded reasons + warnings
```

- **Evidence model:** stable ID, repo/file IDs, relative path, language, evidence type (actual AST
  kinds, `code_chunk`, or `file_metadata`), symbol name/qualname, lines, snippet, retrieval method,
  ranking components, freshness, content hash and index generation.
- **Ranking:** `0.50 × search score + 0.30 × query-term coverage + 0.15 × type priority` plus
  explainable exact-match and dependency bonuses; ties break on type, path, line and ID. No
  confidence percentages and no semantic claims.
- **Deduplication:** identical chunk text is dropped, overlapping/adjacent code chunks from one file
  are merged up to the per-item line limit, file metadata is superseded by symbol/code evidence, and
  distinct symbol IDs are preserved even when their ranges overlap.
- **Freshness:** `files.content_hash` is a full-file SHA-256 written during parsing. Every context
  request re-reads the file once, hashes it, and compares; size/mtime changes are irrelevant. Missing
  hashes, hash mismatch, deleted files, permission errors, binary content, secret patterns and
  invalid ranges become explicit validation statuses and are excluded.
- **Budget:** defaults 12 items / 24,000 chars / 6,000 estimated tokens / 80 lines per item. Clipping
  or exclusion is always marked (`truncated`, `truncation_reason`, excluded reason, warning).
- **No provider:** nothing in this path imports an AI SDK or opens a network connection.

### 2.8 AI assistant

```
question ──▶ query planner ──▶ local retrieval (FTS5 + symbols + paths)
         ──▶ context packer (≤ budget, deduped, line-numbered)
         ──▶ [USER-CONFIGURED PROVIDER]
         ──▶ answer + citations ──▶ validation (citations must exist in index)
```

Retrieval signals, in priority order:

1. Exact symbol name matches (`symbols.name`) → definition snippets.
2. FTS5 keyword matches over `code_chunks` (BM25 ranking).
3. Path/name matches (`files.rel_path`).
4. Graph proximity: 1-hop neighbours of the top hits (cheap architectural context).

Citations are structured objects `{path, start_line, end_line, symbol?}`. After generation, each
citation is **validated against the index**; unknown citations are stripped and the answer is marked
"partially unverified". If nothing relevant is found, the assistant says so and does not call the model.

---

## 3. Data flow: indexing a repository

```
GET    /api/v1/health                liveness + public service identity            (Phase 1)
POST   /api/v1/repos                 register a local directory                     (Phase 2)
GET    /api/v1/repos                 list repositories with counts                  (Phase 2)
GET    /api/v1/repos/{id}            repository details                             (Phase 2)
DELETE /api/v1/repos/{id}            remove RepoAtlas metadata (never disk files)   (Phase 2)
POST   /api/v1/repos/{id}/index      full indexing: structure + parse (202)      (Phase 3)
GET    /api/v1/repos/{id}/index      latest run + final parse statistics           (Phase 3)
GET    /api/v1/repos/{id}/scan/progress  live phase/counters, terminal fallback     (Phase 9.5)
GET    /api/v1/repos/{id}/tree       one directory level                            (Phase 2)
GET    /api/v1/repos/{id}/file       read a source file + parse metadata            (Phase 3)
GET    /api/v1/repos/{id}/search     filename/path/symbol/code search + paging        (Phase 5.1)
GET    /api/v1/repos/{id}/evidence  validated source line range + stale metadata     (Phase 5.1)
POST   /api/v1/repos/{id}/context   ranked, validated evidence within a budget        (Phase 5.2)
GET    /api/v1/fs/roots              local drives + home                            (Phase 2)
GET    /api/v1/fs/directories        folder names only (picker)                     (Phase 2)
GET    /api/v1/repos/{id}/symbols    symbols filtered by path/q/kind                (Phase 3)
GET    /api/v1/repos/{id}/imports    imports/re-exports for a file                 (Phase 3)
GET    /api/v1/repos/{id}/dependencies outbound/inbound edges + status summary     (Phase 3)
GET    /api/v1/repos/{id}/intelligence statistics, parse errors, last run          (Phase 3)
GET    /api/v1/repos/{id}/graph      bounded overview + statistics + limit meta       (Phase 4)
GET    /api/v1/repos/{id}/graph/statistics  NetworkX statistics                         (Phase 4)
GET    /api/v1/repos/{id}/graph/nodes paged/filterable nodes                            (Phase 4)
GET    /api/v1/repos/{id}/graph/edges paged resolved edges                              (Phase 4)
GET    /api/v1/repos/{id}/graph/search node name/path search                            (Phase 4)
GET    /api/v1/repos/{id}/graph/nodes/{file_id} node + in/out relationships             (Phase 4)
GET    /api/v1/repos/{id}/graph/neighborhood selected node neighborhood                 (Phase 4)
GET    /api/v1/repos/{id}/impact     bounded reverse/transitive impact closure            (Phase 7)
GET    /api/v1/repos/{id}/functions  function/method search and paging                    (Phase 9.6)
GET    /api/v1/repos/{id}/functions/{symbol_id}  function identity + file metadata        (Phase 9.6)
GET    /api/v1/repos/{id}/functions/{symbol_id}/graph   bounded call neighbourhood        (Phase 9.6)
GET    /api/v1/repos/{id}/functions/{symbol_id}/impact  direct/transitive callers          (Phase 9.6)
GET    /api/v1/repos/{id}/tests       discovered tests and search                          (Phase 9.7)
GET    /api/v1/repos/{id}/tests/{test_id}  test detail + exercised functions               (Phase 9.7)
GET    /api/v1/repos/{id}/functions/{symbol_id}/tests  tests and risk for a function       (Phase 9.7)
POST   /api/v1/repos/{id}/tests/impact  multi-function test impact                        (Phase 9.7)
GET    /api/v1/repos/{id}/tests/git-impact  changed functions → tests and risk             (Phase 9.7)
POST   /api/v1/repos/{id}/coverage/preview  validate/preview coverage report              (Phase 9.8)
POST   /api/v1/repos/{id}/coverage/import   confirm coverage import                       (Phase 9.8)
GET    /api/v1/repos/{id}/coverage          reports + active report                        (Phase 9.8)
GET    /api/v1/repos/{id}/coverage/summary  repository coverage + freshness               (Phase 9.8)
GET    /api/v1/repos/{id}/coverage/files    matched/unmatched file evidence               (Phase 9.8)
GET    /api/v1/repos/{id}/coverage/files/{file_id}  lines + function coverage             (Phase 9.8)
GET    /api/v1/repos/{id}/coverage/functions/{symbol_id}  runtime + static tests          (Phase 9.8)
POST   /api/v1/repos/{id}/coverage/impact   coverage-aware multi-function impact          (Phase 9.8)
GET    /api/v1/repos/{id}/coverage/git-impact  coverage-aware Git impact                  (Phase 9.8)
GET    /api/v1/repos/{id}/git/status read-only branch/HEAD/status                            (Phase 8.1)
GET    /api/v1/repos/{id}/git/changes bounded staged/unstaged/untracked changes              (Phase 8.1)
GET    /api/v1/repos/{id}/git/diff   bounded one-file unified diff                           (Phase 8.1)
GET    /api/v1/repos/{id}/git/commits bounded local commit history                           (Phase 8.1)
GET    /api/v1/repos/{id}/change-impact changed symbols, impact, chains, tests, freshness     (Phase 8.2)
GET    /api/v1/repos/{id}/review/status review capabilities and consent                       (Phase 8.3)
POST   /api/v1/repos/{id}/review/preview exact review payload preview, no provider call        (Phase 8.3)
POST   /api/v1/repos/{id}/review         explicit previewed, consented review                  (Phase 8.3)
GET    /api/v1/repos/{id}/review/reports/{report_id} validated Markdown/JSON report export     (Phase 8.4)
GET    /api/v1/repos/{id}/ai/status  provider configuration + consent status            (Phase 6)
POST   /api/v1/repos/{id}/ai/consent grant / DELETE to revoke per-repository consent    (Phase 6)
POST   /api/v1/repos/{id}/ai/preview local evidence + exact prompt preview, no egress   (Phase 6)
POST   /api/v1/repos/{id}/ai/ask     grounded answer + backend-validated citations      (Phase 6)
```

All endpoints live under the versioned `/api/v1` prefix. Non-`/api` FastAPI surfaces
(`/api/docs`, `/api/openapi.json`) are documented separately and expose no configuration.

The Phase 7 impact response distinguishes returned nodes from discovered totals, labels
`propagation` versus `context` edges, marks ambiguous same-name symbol matches, and returns the graph
generation so the UI can warn about stale reports.

Phase 8.1 Git inspection is on-demand and read-only. It uses the Git CLI through a hardened
argument-list runner, an exact-root worktree check, NUL-delimited porcelain v2 status, bounded numstat
and unified diffs, and bounded `git log` history. It does not store Git history or diff content in
SQLite. Nested-root worktrees are detected but reported unsupported in this phase.

Phase 8.2 change impact combines the Git change set with the indexed AST/graph. It reads `HEAD` and
working-tree source through bounded, repository-contained paths, parses both sides with Tree-sitter,
compares symbols by qualified name/kind and conservative body fingerprints, and runs the Phase 7
reverse BFS for each indexed changed-file seed. It merges dependents by file ID, keeps shortest chains,
labellers verified versus estimated imports, and distinguishes reverse-import test discoveries from
path/name heuristics. A freshness detector compares the last successful index snapshot with current
file stats and stored SHA-256 hashes. Every changed indexed file is hashed even when size and mtime are
unchanged; full hashing is bounded (16 MiB / 5,000 files), and a repository that exceeds the budget is
reported `partially_current` with `content_verified=false` rather than claimed current. Freshness is
re-run after analysis so a working-tree edit that does not change the generation cannot be presented
as verified current impact. No test is executed and no source content is returned.

Phase 8.3 review reuses the Phase 8.2 change set and Phase 5.2/5.3/6 evidence, consent and provider
infrastructure. The backend builds bounded evidence for changed hunks/symbols, dependents and tests,
generates the exact provider payload, and exposes it only through a preview endpoint that performs no
provider call. Execution requires current consent and the exact preview hash; configuration,
consent, generation and evidence are revalidated before and after the provider call. Model output is
parsed as structured findings and every location/citation is resolved back to backend evidence IDs.
Unknown or cross-repository evidence IDs are removed, unsupported confirmations are downgraded, and
model-supplied paths or line numbers are ignored. Review data is not persisted.

Phase 8.4 export operates on a completed validated review stored briefly in an in-memory cache keyed by
repository and opaque report ID. Markdown and versioned JSON rendering revalidate every evidence ID,
finding/citation location, changed-file/symbol path and dependent/test path against the registered
repository before including it. Reports exclude source snippets, API keys and absolute paths, apply
secret detection to generated text, enforce bounded sizes and sanitized filenames, and are returned as
downloads by the same-origin API. No report is written to disk or uploaded.

Errors are uniform:

```json
{ "error": { "code": "PATH_OUTSIDE_ROOT", "message": "Path escapes repository root." } }
```

---

## 4. Architecture decisions (ADRs)

### ADR-1 — Two processes: Next.js + FastAPI, not one language

**Decision:** Next.js serves UI; FastAPI owns filesystem, parsing, graph and AI.
**Why:** the best Tree-sitter bindings and NetworkX are Python; the best graph UI is React Flow.
Porting one side to the other would cost more than the IPC boundary. The API contract keeps them
decoupled, so either side can be replaced.
**Cost:** two dev servers, two dependency trees. Mitigated by a single `npm run dev` script and a
documented two-terminal flow.

### ADR-2 — All privileged operations in the backend

**Decision:** the frontend never reads files or holds provider keys.
**Why:** one enforcement point for path traversal, deny-lists, size caps and consent checks. A browser
cannot enumerate an arbitrary local directory anyway, so "frontend file access" is not even possible
in the browser — the backend boundary is forced by the platform.
**Cost:** an extra request per file open. Negligible locally.

### ADR-3 — Next.js proxies `/api/*` to FastAPI

**Decision:** browser calls same-origin `/api/*`; Next rewrites to `http://127.0.0.1:8000`.
**Why:** no CORS, no cookie/CSRF complexity, one origin for streaming (SSE), and a single place to add
a session token later.
**Cost:** one extra hop (localhost) and a rewrite config.

### ADR-4 — Tree-sitter via `tree-sitter-language-pack`

**Decision:** depend on `tree-sitter` 0.26.x + `tree-sitter-language-pack` 1.25.x behind our own
`LanguageParser` protocol.
**Why:** one pinned dependency supplies JS/TS/TSX/Python grammars with **prebuilt Windows wheels**
(verified in Phase 0 — no C compiler needed). Individual grammar packages remain a documented
fallback (R4).
**Cost:** larger wheel, third-party bundle. Abstracted so switching is a one-file change.
**Rejected:** regex parsing (violates PRD B2), Node-based parsers (splits the stack, adds a third
runtime), Pygments-only (no AST).

### ADR-5 — SQLite as the only datastore; NetworkX as a computed view

**Decision:** persist files/symbols/edges/chunks in SQLite (WAL). Build a NetworkX graph in memory
per repo on demand.
**Why:** relational tables answer impact queries directly with recursive CTEs; NetworkX adds
algorithms (communities, cycles, centrality) without becoming a second source of truth. This avoids
the classic bug where the graph and the database disagree.
**Cost:** graph rebuild on index change (fast: thousands of nodes) and memory proportional to edges.

### ADR-6 — Confidence model on every relationship

**Decision:** every edge stores `confidence ∈ {verified, estimated}` plus a `reason` and a
`resolution` method.
**Why:** it is the product's core differentiator (PRD §5F). Static analysis cannot be complete;
pretending otherwise is worse than admitting uncertainty.
**Cost:** more schema and UI surface; honest empty states.

### ADR-7 — Deterministic client-side layout

**Decision:** compute a layered (Sugiyama-style) layout in a Web Worker on the client; persist
positions only for user-dragged nodes.
**Why:** keeps layout out of the indexer, avoids server CPU cost, and makes the graph reproducible.
ELK.js (`elkjs`) is the preferred engine for layered DAGs; a simple BFS layering fallback avoids a
hard dependency until graphs get large.
**Cost:** worker bundle; must debounce recomputation on filter changes.

### ADR-8 — No queue/broker; explicit run registry

**Decision:** indexing runs in a bounded thread pool inside the API process, tracked in
`index_runs`.
**Why:** single user, single machine. Redis/Celery would add an install target that contradicts the
constraints. Cancellation = a shared `Event` checked between files.
**Cost:** indexing competes with request handling for CPU; acceptable at MVP scale; the API stays
responsive because parsing releases the GIL and runs are rate-limited.

### ADR-9 — SQLite FTS5 instead of a vector database

**Decision:** full-text search over code chunks + symbol index; no embeddings in MVP.
**Why:** zero extra infrastructure, good enough for "where is this handled?" questions, and it can
run on this hardware. Embeddings are the obvious post-MVP upgrade; the `code_chunks` table is
designed so a future embedding column/table can be added without migration pain.
**Cost:** weaker semantic recall; documented as a limitation (R10).

### ADR-10 — Secrets never enter the index

**Decision:** enforce at scan time (filename deny-list), at read time (content pattern check), and at
serialization time (redaction).
**Why:** a locally indexed `.env` is still a leaked secret if it is rendered in the UI, embedded in a
citation, or sent to a model. Defense in depth, with the strongest gate at the boundary (ADR-2).
Details in [SECURITY.md](SECURITY.md).

### ADR-11 — Pinned, boring versions; TypeScript 5.9, not 7

**Decision:** pin `typescript@5.9.3` even though 7.0.2 exists; pin all Python deps in
`requirements.txt`; commit `package-lock.json`.
**Why:** every extra moving part on an 8 GB machine is a debugging session. Version drift is a bigger
risk than missing a new feature.
**Cost:** deliberate upgrades, handled in Phase 6.

### ADR-12 — Read-only over the target repository

**Decision:** RepoAtlas never writes inside the analysed repo. Caches and DB live in `repo-atlas/data/`.
**Why:** safety and trust. It also avoids clobbering `.gitignore`s or lockfiles and prevents surprises
if the user points it at a live working tree.
**Cost:** all derived state must be keyed by repo path in our own store; stale state must be
invalidated by content hash rather than trust in the repo.

---

### ADR-13 — Background scan thread, reconciled on startup

**Decision:** scanning runs in one daemon thread per repository; `POST /repos/{id}/scan` returns 202
immediately and the client polls `GET /repos/{id}/scan` for the authoritative run and
`GET /repos/{id}/scan/progress` for live stage telemetry.
**Why:** a synchronous scan would hold an HTTP request open for the whole walk, make progress
invisible, and time out on large repositories. A thread registry prevents concurrent scans of the same
repository (409). Live progress stays in memory because it is disposable telemetry: it must not enter
the publication transaction or change the generation. On startup, any `queued`/`running` run left by
a previous process is marked failed and its repository set to `error` — an in-process thread cannot
survive a restart, and a stuck "Scanning" card would otherwise be permanent. The progress endpoint
falls back to that reconciled run row so terminal state survives the restart.
**Cost:** polling every 700 ms instead of push; acceptable locally and far simpler than SSE/websockets.

### ADR-14 — Directories are stored explicitly

**Decision:** add a `directories` table (root row `rel_path = ''`) instead of deriving the tree from
`files.dir_path`.
**Why:** empty folders must appear; one-level listing becomes O(children) rather than a descendant
scan; and the tree must never list a directory as its own child (a bug this schema made obvious).
**Cost:** one extra table and two count refreshes per scan.

### ADR-15 — Folder picking is a narrow server-side API

**Decision:** `GET /fs/roots` and `GET /fs/directories` list drive roots and folder names; there is no
endpoint that returns file contents for browsing.
**Why:** browsers deliberately do not expose absolute filesystem paths. A server-side picker is the
only way to offer "choose a folder" without asking users to type paths from memory.
**Cost:** it lists directory names across local drives. Mitigated by loopback-only binding, no file
contents, no link following, and hiding credential folders (`.ssh`, `.aws`, `.gnupg`, `.terraform`).

### ADR-16 — One SQLite connection per request, thread-shared

**Decision:** `check_same_thread=False` on request connections.
**Why:** FastAPI runs sync endpoints in a threadpool and may create the dependency, run the handler,
and close the connection on different workers. SQLite's default affinity check turns that into a 500.
Each connection is used by exactly one request at a time, so there is no concurrent use.
**Cost:** the safety net against accidental cross-thread reuse is removed; enforced by keeping
connections request-scoped.

### ADR-17 — Tree-sitter through per-language adapters

**Decision:** `tree-sitter-language-pack` behind a `SourceAdapter` protocol; one adapter per language
family (Python, ECMAScript, TypeScript/TSX) with a thread-local parser cache.
**Why:** the Phase 0 audit verified prebuilt Windows wheels on Python 3.14; adapters keep AST-specific
node names out of the pipeline and make adding a language a single file. Parsers are not thread-safe,
so each scan thread gets its own instance.
**Cost:** three adapters and a small cache; grammar upgrades are contained.

### ADR-18 — Explicit resolution status instead of best-effort targets

**Decision:** every import is stored with `status` (`resolved | unresolved | external | ambiguous`),
`confidence`, resolution method and a human-readable reason. Ambiguity produces no target.
**Why:** static analysis cannot be complete; inventing a target would poison the Phase 4 graph and
Phase 5 impact analysis. `external` and `unresolved` are still useful data (what the file depends on).
**Cost:** more UI states and schema columns; the API never returns a guessed path.

### ADR-19 — Per-file savepoints and bounded pages

**Decision:** parse files in 200-row keyset pages, each in a `SAVEPOINT`; a failing file rolls back
alone and is marked `failed` while the run continues.
**Why:** one malformed or pathological file must not discard a whole repository index, and the process
must stay bounded on an 8 GB machine. Keyset pagination avoids holding a read cursor open while
writing to the same SQLite connection.
**Cost:** extra transaction bookkeeping and a final aggregation pass.

### ADR-20 — Heuristic Python source roots

**Decision:** discover Python import roots from the repository root, `src/`, directories containing
project markers, and parents of top-level packages.
**Why:** `from app.services import users` is common in monorepos where `app/` lives under
`apps/api/`. A fixed root would classify local imports as external (observed and fixed during
Phase 3 verification).
**Cost:** unusual layouts can still be misclassified; ambiguity is reported rather than guessed.

### ADR-21 — Graph as a cached NetworkX view over SQLite

**Decision:** build a `networkx.DiGraph` from `files` + resolved `edges`, cache one graph per
`(database, repo, index_generation)`, and invalidate by generation/deletion. SQLite stays the only
source of truth.
**Why:** NetworkX gives degrees, components and neighborhood BFS without a second datastore, and the
generation key makes staleness impossible after a scan. One cached graph respects the 8 GB budget;
subsequent UI interactions reuse it instead of rebuilding.
**Cost:** the first request after indexing pays a build (~450 ms for 170 files); switching repos
evicts the previous graph.

### ADR-22 — Draw only resolved local imports; aggregate by file pair

**Decision:** normal edges are `status='resolved'` file→file imports, collapsed per ordered pair with
nested declarations. External/unresolved/ambiguous declarations are exposed as counters, detail
lists and statistics only.
**Why:** drawing unresolved or external imports would require synthetic nodes and imply relationships
that do not exist. Aggregating pairs keeps a 275-edge repository readable in React Flow while
preserving per-import detail (type, symbol, confidence, reason) on selection.
**Cost:** edge counts are file pairs, not declarations; both numbers are reported explicitly.

### ADR-23 — Bounded views with explicit limit metadata

**Decision:** overview and neighborhood are capped (150/300 and 50/100 by default, configurable);
truncation is deterministic by degree/path and always reported with total/omitted counts, effective
limits and a narrowing suggestion.
**Why:** never load an unlimited graph into an 8 GB browser. Silent truncation would make the
visualisation misleading; explicit metadata lets the UI explain what is hidden.
**Cost:** users must filter or expand to see omitted nodes; the UI surfaces this rather than hiding it.

### ADR-24 — Deterministic layered layout with wrapping

**Decision:** compute a top-down layered layout in the browser from resolved edges; wrap layers wider
than 10 nodes into rows; group cyclic nodes in one residual row; open at a readable zoom focused on
the most connected file when a full fit would be illegible.
**Why:** a stable, reproducible layout avoids server CPU and jumpy re-layouts; wrapping keeps the
aspect ratio usable at 150 nodes. The full Fit view remains available. The layout runs synchronously
on the main thread — with the enforced 150-node default, a Web Worker is unnecessary (this refines
ADR-7's worker detail; revisit if the cap grows).
**Cost:** not a full Sugiyama/SCC layout; very dense graphs still require zooming and filtering.

### ADR-25 — Reuse `code_chunks` + FTS5 for source retrieval

**Decision:** populate the existing Phase 0 `code_chunks` table with bounded 12-line windows
(3-line overlap) during parsing and query it through the existing FTS5 external-content table. No
second index, no embeddings and no new migration.
**Why:** the schema and triggers were already designed for retrieval (ADR-9); chunk windows keep
line spans accurate without duplicating whole files, and BM25 provides deterministic ranking. The
same query service also reads `files` and `symbols`, so filename/path/symbol search reuses existing
indexes.
**Cost:** FTS5 tokenization normalizes punctuation and underscores, so "exact text" means an exact
token phrase rather than a byte-for-byte substring; chunk results may overlap by three lines.

### ADR-26 — Full-file hashes for evidence freshness

**Decision:** store a SHA-256 of the raw indexed bytes in the already-present `files.content_hash`
column and require a match before evidence is returned. `code_chunks.chunk_hash` remains a per-window
hash only.
**Why:** size and modification time can both stay unchanged across an edit; a content hash detects
it. Reusing the existing nullable column avoids a migration, and hashing happens once during parsing
and once per unique candidate file per context request.
**Cost:** a context request reads each candidate file (bounded to 1 MiB) instead of only the cited
lines; old indexes without hashes are reported stale until a rescan.

### ADR-27 — Call edges extend `edges`; unresolved calls stay declarations

**Decision:** add `kind='calls'` rows to the existing `edges` table instead of a new call table.
Resolved calls use `src_symbol_id`/`dst_symbol_id`; unresolved calls keep the caller and source
location with null target ids and an explicit status/reason.
**Why:** import and call relationships share repository/file/line/resolution metadata, cascade
cleanup, publication mapping and generation semantics. A second normalized graph would duplicate
those invariants and risk stale targets. Staging uses path + symbol-span references, so publication
maps to stable ids atomically.
**Cost:** call edges need a call-only staging reference and targeted re-parsing of unchanged callers
when a callee changes. The alternative — silently dropping those callers or re-parsing the whole
repository — was rejected as incorrect or wasteful. Only partial indexes were added (migration
`0004`).

### ADR-28 — Test discovery and mapping are a generation-scoped derived catalog

**Decision:** do not persist test discovery or test→function relations. Derive them from `symbols`
and `edges` on demand and cache one immutable catalog per `(database, repo_id, index_generation)`.
**Why:** tests are symbols and call relationships are already generation-versioned. Persisting a
second mapping would duplicate call edges and require custom incremental invalidation for renames,
import changes and unresolved calls. A generation-keyed catalog is automatically current after
publication and cannot expose a half-built test graph.
**Cost:** the first request parses JavaScript/TypeScript test declarations and walks resolved call
edges; later requests reuse the catalog. Hashing/path/security work remains bounded by the existing
index. This is the smallest correct design and avoids destructive schema changes.

---

### ADR-29 — Coverage is normalized evidence; aggregate reports are not per-test attribution

**Decision:** persist normalized report/file/line/function coverage and one active report per
repository; never store the raw report or infer per-test attribution.
**Why:** coverage formats provide aggregate executed lines, not which test executed them. Storing a
per-test mapping would fabricate evidence. Normalized rows support bounded summaries, line evidence,
function status and freshness without re-parsing on every request; retaining older reports makes
replacement explicit and auditable.
**Cost:** coverage lines can be numerous, so imports are capped, line responses are bounded, and
freshness uses generation/hash/revision rather than import time. Function coverage snapshots are
matched back by path/qualname if symbol row ids change, with stale freshness surfaced rather than
silently remapped.

---

## 5. Performance budget

| Operation | Budget | Approach |
| --- | --- | --- |
| Directory listing (1 dir) | < 50 ms | `scandir`, no recursive walk |
| File open (≤ 1 MB) | < 100 ms | single capped read, no re-parse on the request path |
| Index 2,000 files | < 60 s | streaming walk, staged writes, atomic publication |
| Incremental re-index (no changes) | measured (see 5.1) | hash-only walk; no parsing or publication of unchanged rows |
| Graph payload (1,000 nodes) | < 1 MB | compact arrays, server-side filter, no per-node metadata |
| Impact query (3 hops) | < 100 ms | recursive CTE with `depth` guard and indexes |

Measured in Phase 2: a 128-file / 47-directory repository scanned inside a sub-second window on this
machine; the tree endpoint returns one level in a few milliseconds. Memory stays flat because batches
are streamed and no repository tree is held in memory.

Measured in Phase 3: this repository (156 stored files, 123 parsed Python/TS/TSX files) produced
1,165 symbols and 668 import declarations in **529 ms** end to end; the API process settled at ~37 MB
working set. Parsing is CPU-bound; because only new and modified files are parsed, that cost scales with the
change rather than the repository size.

Measured in Phase 4 (170 files, 275 resolved file pairs, 405 resolved import declarations): first
graph build ~0.45–1.7 s depending on load; cached overview **22–36 ms** (236 KB payload); neighborhood
~60 ms; statistics ~42 ms. The overview is limited to 150 nodes (20 files omitted, reported in meta).
The cached Uvicorn process held ~19 MB idle beside the ~78 MB Next server.

Measured in Phase 5.1 (175 stored files, 140 parsed source files): **1,984 chunks** indexed (FTS row
count matches). A full structure + parse + chunk rescan took **3.25 s**; repeated rescans kept the
chunk count identical. Search latency was ~27–79 ms for common code queries, 41 ms for a symbol
query and ~51 ms for a 40-line evidence read. Uvicorn's worker settled at ~79 MB working set.

Measured in Phase 5.2 (181 stored files, 144 parsed, 2,145 chunks, all parsed files hashed): rescan
with full-file hashing **2.7–5.1 s**; symbol context **204 ms** (12 items, 5,392 chars); code context
**103 ms** (11 items, 5,404 chars); an eight-item natural-language context took **179 ms** after
per-term recall expansion and stopword filtering. Context reads at most 60 candidate files of 1 MiB,
hashes each once and never loads the repository.

### 5.1 Phase 9.3 incremental indexing benchmarks

The reproducible harness is `apps/api/benchmarks/incremental_indexing.py`. Run it from `apps/api`:

```
..\..\.venv\Scripts\python.exe -m benchmarks.incremental_indexing --size small --repetitions 3
..\..\.venv\Scripts\python.exe -m benchmarks.incremental_indexing --size large --repetitions 3
..\..\.venv\Scripts\python.exe -m benchmarks.incremental_indexing --size both --repetitions 2 --output <dir>
```

Fixtures are generated deterministically (small: 177 files, 165 parseable; large: 2,135 files,
2,103 parseable, 1,600 Python modules plus TypeScript modules and a tsconfig alias fixture). Each
repetition uses a fresh temporary repository, isolated `atlas.db`, and isolated staging directory.
Fixture generation and app startup are excluded from timings, and every fixture file is read once
before timing to remove first-touch file-cache/antivirus cost. Wall time runs from `POST /scan` to
the terminal status; server time is the scanner's own `total_ms`. Every scenario asserts correctness
(file counts, parsed counts, delete/rename/config effects, graph/search results) and checks
foreign-key and FTS integrity. CPU time and RSS are not measured.

Large-fixture medians (three repetitions; this documented environment only, not a universal
performance guarantee):

| Scenario | Median | Server median |
| --- | --- | --- |
| Initial scan | 8.50 s | 8.42 s |
| Unchanged rescan | 2.25 s | 2.18 s |
| 50 modified files | 3.23 s | 3.14 s |
| 20 new files | 8.25 s | 8.12 s |
| 10 deleted files | 8.49 s | 8.42 s |
| 5 renamed files | 7.83 s | 7.76 s |
| Resolver configuration change | 8.21 s | 8.13 s |
| Truncated scan | 0.17 s | 0.11 s |

Graph: first build 36.59 ms, cached 0.09 ms, statistics 7.01 ms, neighborhood 0.75 ms.
Search: filename 25.24 ms, symbol 11.06 ms, FTS 11.89 ms.
Cancellation: request 18.32 ms, accepted-to-idle 37.81 ms (all accepted, none published).

Phase 9.2 comparisons are **indicative only**: the historical fixture and methodology differ.
Bottlenecks observed in these measurements (not optimizations already applied): (1) full-tree
hashing dominates unchanged scans (~2.1 s of 2.25 s); (2) importer re-resolution dominates any
file-set or resolver-config change (staging rises from ~0.02–0.12 s to 5.4–6.0 s); (3) filename
`LIKE` search is slower than symbol and FTS search on this fixture.

### 5.2 Phase 9.4 optimizations

Two measured bottlenecks were addressed without changing the architecture:

1. **File hashing** runs in a bounded thread pool (`min(8, CPU count)`; sequential below 32 files). Every file is still opened and SHA-256 hashed over its raw bytes, so same-size content edits and edits with restored timestamps remain detected.
2. **Importer re-resolution** now builds one `PathImportTargets` per scan and creates the staging edge-reference table once per targets instance, instead of re-normalising the entire path set for every importer. On the large fixture that removed roughly 2,000 × 2,135 redundant path normalisations and ~2,000 DDL calls.

Large fixture (2,135 files), three repetitions each, same machine and warm fixture cache, runs executed back-to-back. The machine was more loaded than during the Phase 9.3 audit, so absolute values differ; compare only the two columns:

| Scenario | Before (median) | After (median) | Change |
| --- | --- | --- | --- |
| Initial scan | 13.69 s | 13.33 s | −3% (parsing/publication dominated) |
| Unchanged rescan | 3.25 s | 2.23 s | −31% |
| 50 modified files | 5.52 s | 3.10 s | −44% |
| 20 new files | 14.35 s | 2.78 s | −81% |
| 10 deleted files | 13.22 s | 3.24 s | −76% |
| 5 renamed files | 10.52 s | 2.98 s | −72% |
| Resolver configuration change | 9.20 s | 2.80 s | −70% |
| Truncated scan | 0.196 s | 0.241 s | run-to-run noise |

Phase timings confirm the cause: unchanged-scan hashing fell from 3.08 s to 1.85 s; staging for file-set changes fell from 5.3–6.6 s to 0.4–0.5 s. A micro-profile measured 2,135 sequential hashes at 2.61 s versus 1.48 s with eight threads, and `PathImportTargets` construction at 5.2 ms (≈10.5 s across ~2,000 importers) before the reuse fix. Graph and search code were not modified; their medians varied with machine load (for example filename search 52 ms before, 53 ms after) and are neither an improvement nor a regression.

**Filename search investigation:** the SQL itself takes ~0.5–0.8 ms and already uses the `(repo_id, name)` index for the repository filter; the leading-wildcard `LIKE` cannot use a name index. The remaining ~25–50 ms is snippet materialisation, which reads up to 20 lines from each of the 20 returned files. No query or index change reduces that without changing response content, so it was left unchanged.

**Remaining bottlenecks:** initial scans are dominated by Tree-sitter parsing and the FTS-triggered chunk inserts during publication; filename result snippets are dominated by per-file reads. Both are correct by design and were not optimised in this phase.

### 5.3 Phase 9.5 live progress and cancellation UX

Phase 9.5 adds observable progress without putting telemetry on the publication path:

- `GET /repos/{id}/scan/progress` returns an in-memory phase, elapsed time and monotonic stage counters. It never opens the publication transaction and never changes `index_generation`.
- Hashing reports every 32 completed files and intelligence reports once per parsed page. Both are O(pages + files/32) cheap Python calls, not per-file I/O.
- The scan card renders a determinate bar only when a real denominator exists (discovered files while hashing, staged files while parsing). Discovery, classification, staging, re-resolution and publication stay indeterminate.
- Terminal states are immutable and run-scoped: a delayed update from a superseded run is ignored, and a late same-run response cannot revert `completed`/`failed`/`cancelled` to `running`.
- On reload the client loads each repository's latest run once, so a cancelled or failed outcome remains visible after the worker is gone. After a process restart the API falls back to the reconciled `index_runs` row.

Large fixture (2,135 files), two repetitions, same harness as Phase 9.4. This run had a more loaded machine, so the columns are **indicative only** and should not be read as a regression measurement:

| Scenario | Phase 9.4 median (3 reps) | Phase 9.5 median (2 reps) |
| --- | --- | --- |
| Initial scan | 13.33 s | 18.91 s |
| Unchanged rescan | 2.23 s | 2.97 s |
| 50 modified files | 3.10 s | 3.89 s |
| 20 new files | 2.78 s | 3.31 s |
| 10 deleted files | 3.24 s | 3.36 s |
| 5 renamed files | 2.98 s | 3.44 s |
| Resolver configuration change | 2.80 s | 3.87 s |
| Truncated scan | 0.241 s | 0.360 s |

Cancellation remained accepted twice out of two: request median 54.79 ms, accepted-to-idle 70.25 ms, with no publication. Graph and search medians also moved with load (for example graph first build 80–384 ms), so none of these deltas isolate the progress callback. The structural argument is stronger: the progress writes are a dictionary update under a per-repository lock and the hot loops were unchanged.

### 5.4 Phase 9.6 call-graph cost

Call extraction and resolution add work proportional to parsed files and resolved call sites, not to repository size on every scan. Large fixture (2,135 files), one post-optimization repetition on the same loaded machine; compare only within this run:

| Scenario | Phase 9.5 median (2 reps) | Phase 9.6 (1 rep) |
| --- | --- | --- |
| Initial scan | 18.91 s | 20.07 s |
| Unchanged rescan | 2.97 s | 2.99 s |
| 50 modified files | 3.89 s | 3.52 s |
| 20 new files | 3.31 s | 3.56 s |
| 10 deleted files | 3.36 s | 3.61 s |
| 5 renamed files | 3.44 s | 3.60 s |
| Resolver configuration change | 3.87 s | 3.42 s |
| Truncated scan | 0.360 s | 0.386 s |

The first implementation re-parsed every unchanged importer when the file set changed and pushed add/delete/rename/config to ~9.2–9.8 s. The final implementation compares staged and published import signatures and re-parses call sites only for importers whose bindings actually changed (plus direct callers of changed/deleted targets and known unresolved callers). That returned those scenarios to ~3.4–3.6 s.

A separate generated 400-file repository (800 functions, 400 same-file calls) produced a 0.67 MB database and indexed in 3.31 s. Function list 50 results: 18.9 ms; depth-2 call graph: 17.7 ms; depth-5 call impact: 17.2 ms. SQLite `dbstat` was unavailable on this build, so per-edge storage could not be isolated; total database size is reported instead.

Call-graph query bounds: depth 1–8 for neighbourhoods, 1–10 for impact, 400 nodes/800 edges for graphs and 500 nodes for impact. Duplicate call sites are preserved deliberately; duplicate nodes are not. The schema added only three partial indexes.

### 5.5 Phase 9.7 test-impact cost

A generated 200-file repository (100 production modules, 100 Python tests, 300 symbols, 200 resolved
calls) measured on the audit machine:

| Operation | Result |
| --- | ---: |
| Full index | 1.69 s |
| Database | 0.42 MB |
| Tests discovered | 100 |
| First test catalog request | 84.2 ms |
| Cached catalog request | 12.3 ms |
| Single-function tests | 15.8 ms |
| 20-function test impact | 22.0 ms |

The catalog is derived, so there is no additional relationship storage. First-request cost is
dominated by reading/parsing JavaScript/TypeScript test files and building the call adjacency; Python
tests reuse published symbols/edges. Catalog entries are capped (500 test files, 2,000 tests, 500
relations/test) and traversal depth is capped at 6. Multi-function impact accepts at most 50 ids.

### 5.6 Phase 9.8 coverage-import cost

Generated 200-file Python repository with a 200-record LCOV report (400 reported lines, 400
functions), one run on the audit machine:

| Operation | Result |
| --- | ---: |
| LCOV parse | 2.3 ms |
| Preview + import (200 files) | 253.4 ms |
| Database growth | 84.0 KB |
| Repository coverage summary | 13.1 ms |
| Single-function coverage | 25.9 ms |
| 20-function coverage-aware impact | 19.4 ms |

Import cost is dominated by symbol lookup, line ownership and function-status writes, not by source
reads. The importer never reads repository source files; it maps only normalized line records to
already-indexed spans. Report size, file count, line count and returned line arrays are capped.

Memory guards: stream directory scans; never load a whole repo into memory; cap file size at 1 MB
by default; cap graph responses at 500 nodes (default 150) with a "narrow your filters" state; cap
search pages at 50 results, FTS merge fetches at 200 per mode and context candidates at 60 after
ranking (120 hits fetched).

---

## 6. Directory structure (created in Phase 0)

```
repo-atlas/
├─ apps/
│  ├─ api/
│  │  ├─ app/
│  │  │  ├─ api/          # routers
│  │  │  ├─ core/         # config, errors, logging
│  │  │  ├─ db/           # connection, migrations, queries
│  │  │  ├─ indexer/      # scan/filter/parse/persist pipeline
│  │  │  ├─ parsers/      # tree-sitter adapters + queries
│  │  │  ├─ analysis/     # resolver, graph, impact
│  │  │  ├─ git/          # read-only Git inspection
│  │  │  └─ ai/           # retrieval, prompting, providers
│  │  └─ tests/
│  │     ├─ fixtures/     # tiny sample repos
│  │     ├─ unit/
│  │     └─ integration/
│  └─ web/
│     ├─ app/
│     ├─ components/{tree,code,changes,architecture,impact,assistant,ui}/
│     ├─ lib/{api,graph,utils}/
│     ├─ public/
│     └─ styles/
├─ data/                  # runtime DB + cache (git-ignored)
├─ docs/
└─ scripts/
```

---

## 7. What is deliberately absent

No Docker, no Redis, no Postgres, no message queue, no auth server, no ORM migration framework
beyond numbered SQL files, no microservices, no Kubernetes, no SSR data fetching from a remote API,
no embeddings service. Every one of these would add an install or operational step that the stated
constraints do not justify.
