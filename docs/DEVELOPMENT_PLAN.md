# RepoAtlas — Development Plan

**Phase 8.4 status: complete.** See [PHASE-8.4-IMPLEMENTATION.md](PHASE-8.4-IMPLEMENTATION.md).
**Phase 8.3 status: complete.** See [PHASE-8.3-IMPLEMENTATION.md](PHASE-8.3-IMPLEMENTATION.md).
**Phase 8.2 status: complete.** See [PHASE-8.2-IMPLEMENTATION.md](PHASE-8.2-IMPLEMENTATION.md).
**Phase 8.1 status: complete.** See [PHASE-8.1-IMPLEMENTATION.md](PHASE-8.1-IMPLEMENTATION.md).
**Phase 7 status: complete.** See [PHASE-7-IMPLEMENTATION.md](PHASE-7-IMPLEMENTATION.md).
**Phase 6 status: complete.** See [PHASE-6-IMPLEMENTATION.md](PHASE-6-IMPLEMENTATION.md).
**Phase 5.3 Stages 1–2 status: complete.** See
[PHASE-5.3-ARCHITECTURE.md](PHASE-5.3-ARCHITECTURE.md) and
[PHASE-5.3-IMPLEMENTATION.md](PHASE-5.3-IMPLEMENTATION.md).

---

## 1. Environment facts this plan is built around

| Constraint | Value |
| --- | --- |
| OS | Windows 11 Pro, 64-bit |
| RAM | ~7.7 GB total (0.67 GB free at audit) |
| Python | 3.14.0 via `py` (not on `PATH` as `python`) |
| Node | 22.19.0, npm 10.9.3 |
| Database | SQLite 3.50.4 with FTS5 ✅ |
| Parsing | Tree-sitter 0.26.1 + language pack 1.25.0 verified on 3.14/Windows |

Two consequences shape the plan:

1. **One interpreter, pinned:** every command uses `py -3.14` or the activated `.venv`. Never bare
   `python` (it does not exist) and never the 3.13 Store interpreter.
2. **Memory is scarce:** only one dev server gets to be heavy at a time where possible, large-file
   caps are non-negotiable, and the graph endpoint is bounded.

---

## 2. Recommended first action: move out of OneDrive

The project currently lives at:

```
C:\Users\panta\OneDrive\Documents\Default Project\repo-atlas
```

`node_modules/` and `.venv/` will contain >100,000 files. OneDrive will attempt to sync them, which
causes constant disk/CPU churn, sync conflicts, and can corrupt SQLite WAL files mid-write.

**Recommended target:** `C:\dev\repo-atlas`.

```powershell
New-Item -ItemType Directory -Force C:\dev | Out-Null
Move-Item "C:\Users\panta\OneDrive\Documents\Default Project\repo-atlas" C:\dev\repo-atlas
```

If the project must stay in OneDrive: right-click the folder → *OneDrive* → *Always keep on this
device*, and pause syncing for `node_modules`, `.venv`, and `data`. Moving is safer and faster.

Also enable long paths (deep repos, Windows 260-char limit):

```powershell
git config --global core.longpaths true
```

---

## 3. Dependency installation (exact commands)

Do this **after** moving the folder. Nothing here was executed during Phase 0.

### 3.1 Backend

```powershell
cd C:\dev\repo-atlas

py -3.14 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # only if activation is blocked
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r apps\api\requirements.txt
```

`apps\api\requirements.txt` (to be created in Phase 1; pins verified in Phase 0):

```txt
fastapi==0.162.2
uvicorn[standard]==0.54.0
pydantic==2.14.3
tree-sitter==0.26.1
tree-sitter-language-pack==1.25.0
networkx==3.7
httpx==0.28.1
pytest==9.2.0
```

Add `pytest-asyncio` and `httpx`-based test extras only when needed, pinning at that moment.
No C/C++ compiler is required — every package above resolves to a Windows binary wheel on 3.14.

Sanity check:

```powershell
python -c "import fastapi, tree_sitter_language_pack, networkx, sqlite3; print('ok')"
```

### 3.2 Frontend

Create the Next.js app **inside** the workspace (Phase 1):

```powershell
npm create next-app@latest apps\web -- --typescript --tailwind --eslint --app --src-dir=false --import-alias "@/*" --no-turbopack
```

Then install the graph and test dependencies:

```powershell
cd apps\web
npm install @xyflow/react@12.12.1
npm install -D vitest@5.1.0 typescript@5.9.3 @testing-library/react @testing-library/user-event jsdom
```

Notes:
- `--no-turbopack` is intentional: Turbopack is fast but adds memory pressure; use webpack (default)
  or switch deliberately after measuring.
- **Tailwind v4** is CSS-first. `tailwind.config.js` is optional; the theme is declared in
  `globals.css` with `@import "tailwindcss";` and `@theme { … }`, and `@tailwindcss/postcss` handles
  the build. Do not paste v3 tutorials into this project.
- Pin `typescript@5.9.3`. Do **not** accept the latest (7.x) for now (ADR-11, risk R5).

### 3.3 Run both services

Terminal 1:

```powershell
cd C:\dev\repo-atlas
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --host 127.0.0.1 --reload --port 8000 --app-dir apps\api
```

Terminal 2:

```powershell
cd C:\dev\repo-atlas\apps\web
npm run dev
```

Open `http://localhost:3000`. Health check: `GET http://127.0.0.1:8000/api/health` → `{"status":"ok"}`.

---

## 4. Roadmap

Seven phases. Each has an explicit gate; do not start the next one until the gate passes.

```
P1 Scaffold ──▶ P2 Explorer ──▶ P3 Code Intelligence ──▶ P4 Graph
                                      │
                                      └──▶ P5 Impact (delivered as P7) ──▶ P6 AI ──▶ P8 Hardening
```

### Phase 1 — Scaffolding and environment

**Goal:** two servers, one database, a design system — no features.

Tasks
1. Root `package.json` with npm workspaces (`apps/web`), scripts: `dev`, `build`, `lint`, `test`.
2. `apps/api/requirements.txt`, `apps/api/pytest.ini`, `apps/api/app/main.py` with `/api/health`.
3. `apps/api/app/core/config.py`: data dir, limits, CORS-off defaults, loopback binding.
4. `apps/api/app/db/`: connection factory, migration runner, `0001_init.sql` from [DATABASE.md](DATABASE.md).
5. `apps/web` scaffold; Tailwind v4 theme tokens (surface, border, accent, text scale); base layout.
6. `next.config.ts` rewrite `/api/:path*` → `http://127.0.0.1:8000/api/:path*`.
7. `components/ui/`: Button, Panel, Badge, Tabs, Input, EmptyState, Skeleton.
8. `scripts/dev.ps1` to start both processes.

Gate
- `GET /api/v1/health` returns ok; DB file created with all migrations applied.
- Frontend renders an empty workspace shell at 1280×720 with no console errors.
- `pytest` runs 1 passing health test; `vitest run` passes 1 placeholder test.

**Status: complete (9 Nov 2026).** Delivered and verified: 24 backend tests, 14 frontend tests, clean
lint and type-check, successful production build, working proxy health check, and loopback-only
binding. Deviations are recorded in
[PHASE-1-IMPLEMENTATION.md](PHASE-1-IMPLEMENTATION.md) §4.

Effort: 1–2 sessions.

### Phase 2 — Repository import and explorer

**Goal:** point at a folder, browse it.

Tasks
1. `POST /api/v1/repos` — validate directory, normalize path, reject duplicates, detect Git.
2. Scanner: iterative `os.scandir` walk, exclusion lists, binary sniff, size cap, link policy, depth cap.
3. Persist `files` and `directories` rows; compute `language` from extension.
4. `GET /api/v1/repos`, `GET /api/v1/repos/{id}`, `DELETE /api/v1/repos/{id}`.
5. `GET /api/v1/repos/{id}/tree?path=` one-level listing from the `directories` table.
6. `GET /api/v1/repos/{id}/file?path=` with size/secret/binary refusals and line counts.
7. UI: repository manager, folder picker, file tree, search, syntax-highlighted viewer.
8. `POST /api/v1/repos/{id}/scan` background run with progress counters (no parsing yet).

Gate
- Import any local repo; 2,000 files listed in < 3 s.
- `node_modules`, `.git`, `.env` never appear.
- Path traversal payloads (`..\..\Windows\win.ini`, absolute paths, encoded variants) return 400.
- Tree expands lazily; opening a 500 KB file renders in < 200 ms.

**Status: complete (9 Nov 2026).** Delivered and verified: **91 backend tests, 29 frontend tests**,
clean lint/type-check, production build, and a browser end-to-end run on a real repository
(128 files, 47 folders, 97 source files). Deviations from this plan: full rescan instead of
incremental, background scan thread with polling, an explicit `directories` table, folder-picker
endpoints, and binaries/generated files excluded rather than stored. Details in
[PHASE-2-IMPLEMENTATION.md](PHASE-2-IMPLEMENTATION.md) §7.

Effort: 2–3 sessions.

### Phase 3 — Code intelligence

**Goal:** real structure from ASTs.

Tasks
1. `LanguageParser` protocol; `TreeSitterParser` using `tree_sitter_language_pack`.
2. Extractors: JS, TS, TSX, Python → symbols, imports, exports, local calls, heritage.
3. Import resolver: relative paths, extension probing (`/index.ts`, `/index.js`), Python module →
   path, tsconfig `baseUrl`/`paths` (estimated), package externals, unresolved handling.
4. Confidence assignment + reason strings; unit tests asserting the contract table in ARCHITECTURE.md.
5. Incremental indexing by `content_hash`; `index_runs` bookkeeping; cancellation event.
6. Symbol and edge persistence; chunking + FTS triggers.
7. Fixture repos under `apps/api/tests/fixtures/` (one JS, one TS-with-aliases, one Python package).

Gate
- On a real repo, ≥95% of files with supported extensions parse without error.
- Symbols have correct line ranges (spot-checked against the file, asserted in tests).
- Re-index of an unchanged repo performs zero parses and finishes in < 5 s.
- Every `estimated` edge has a non-empty `reason`.

**Status: complete (10 Nov 2026).** Delivered: Tree-sitter adapters for Python, JavaScript,
TypeScript and TSX; symbols with parameters/visibility/docstrings/parent links; import declarations
and explicit resolution statuses; migration 0003; five new API endpoints; symbol outline, search and
jump-to-line highlighting. Verified with **137 backend tests, 37 frontend tests**, a clean
lint/type-check/build, and a real repository run (123 parsed files, 1,165 symbols, 668 imports,
529 ms). Deviations: full re-parse instead of hash-incremental (the "zero parses" gate item is
therefore **not met**), class heritage/local call edges deferred to Phase 4, FTS chunk population
deferred to Phase 6, and no indexing-cancellation endpoint. Details in
[PHASE-3-IMPLEMENTATION.md](PHASE-3-IMPLEMENTATION.md) §9.

Effort: 3–4 sessions. **Highest-risk phase** — budget accordingly.

### Phase 4 — Visual architecture

**Goal:** the graph is useful, not just pretty.

Tasks
1. `GET /api/repos/{id}/graph` with server-side filters and node/edge caps.
2. React Flow canvas: custom file node (name, language dot, in/out degree), verified solid edges,
   estimated dashed edges.
3. Web Worker layout (ELK or BFS layering); persist manual drag positions in `localStorage`.
4. Inspector panel: path, language, symbols, inbound/outbound lists, "open file" action.
5. Filter bar (language, edge kind, confidence), search with highlight + `fitView` on match.
6. Focus mode (node + N hops), minimap, sensible empty/too-large states.

Gate
- 1,000-node graph loads in < 2 s and pans at ≥30 fps on this machine.
- Clicking a node shows correct relationships (verified against `edges` for 5 sampled nodes).
- Filters change node/edge counts consistently with the API response.

**Status: complete (10 Nov 2026).** Delivered: NetworkX graph engine with generation-keyed cache,
seven graph endpoints, bounded overviews/neighborhoods with explicit limit metadata, deterministic
wrapped layered layout, React Flow map with filters/search/zoom/fit/reset, node and edge inspectors,
statistics, unresolved-info toggle and Code Explorer links. Verified with **149 backend tests,
55 frontend tests**, clean lint/type-check/build, and a real 170-file graph (150 nodes / 275 edges
drawn, 405 resolved declarations, ~450 ms first build). Deviations from the plan: per-file-pair
aggregated edges instead of one edge per declaration; external/unresolved shown as metadata, not
synthetic nodes; cycle layout is not SCC-aware; layout runs synchronously instead of in a Web Worker
(the 150-node cap makes it unnecessary); no graph persistence/background warmup. The
"1,000-node / 30 fps" gate was **not exercised** because the default and hard overview caps are
150/500 nodes on this machine; sizing is documented in
[PHASE-4-IMPLEMENTATION.md](PHASE-4-IMPLEMENTATION.md) §9.

Effort: 3–4 sessions.

### Phase 5.1 — Source retrieval and search

**Goal:** build the retrieval foundation before any AI: precise, repository-scoped source search and
secure evidence reads.

Tasks
1. Populate `code_chunks` during parsing with bounded line windows; reuse FTS5 and its triggers.
2. `GET /api/v1/repos/{id}/search` with `q`, `type=auto|all|filename|path|symbol|code`, `language`,
   `directory`, `page`, `page_size` (plus legacy `limit`).
3. `GET /api/v1/repos/{id}/evidence` with exact line ranges, staleness detection and 404 for deleted
   files.
4. Snippet generation from chunks or validated disk reads; never return absolute paths.
5. Secret/binary exclusion, pagination caps, deterministic IDs and cross-repository isolation.
6. Keep the Phase 2 explorer search contract working through the default `auto` mode.

Gate
- Filename, path, symbol, exact-phrase, case-insensitive and multi-keyword queries work against a
  real imported repository.
- Line numbers and snippets match the source; deleted/modified files are handled safely.
- Secret and binary files never appear in code results; traversal and symlink escapes are rejected.
- All Phase 1–4 tests pass alongside new retrieval tests; lint/type-check/build stay clean.

**Status: complete (10 Nov 2026).** Delivered: chunk indexing (12-line windows, 3-line overlap),
FTS5 token-safe query builder, five search modes plus merged `all`, secure evidence reader,
repository filtering/pagination and 24 new tests. Verified with **173 backend tests** and **55
frontend tests**, clean lint/type-check/build, and a real 175-file repository (1,984 chunks; 3.25 s
rescan; 27–79 ms code queries). No migration was needed. Deviation: FTS5 is token-based, so "exact
text" is an exact token phrase rather than a byte substring.

Effort: 1–2 sessions.

### Phase 5.2 — Context building and evidence validation

**Goal:** turn retrieval hits into reliable, fresh, budgeted context before any provider exists.

Tasks
1. Structured evidence model (stable ID, repo/file, path, language, evidence type, symbol, lines,
   snippet, retrieval method, ranking, freshness, generation, content hash).
2. Deterministic ranking with explainable components (search score, query-term coverage, type
   priority, exact-match and dependency bonuses).
3. Deduplication: identical snippets, overlapping/adjacent chunks, superseded file metadata, and
   distinct-symbol preservation.
4. Context builder with item/character/token/line budgets, selected and excluded evidence, warnings
   and completeness status.
5. Full-file SHA-256 freshness in the existing `files.content_hash` column; reject stale, missing,
   inaccessible, secret-shaped and invalid-range evidence.
6. `POST /api/v1/repos/{id}/context` with validated schemas and optional expected generation.
7. Tests for freshness, same-size/same-mtime edits, secrets, isolation, budgets and determinism.

Gate
- Context works on a real repository; ranking and IDs are deterministic.
- Overlapping/duplicate evidence is handled without losing distinct symbols.
- Budgets are enforced and every truncation/exclusion is explained.
- Same-size/same-mtime changes, deletions and inaccessible files are rejected.
- Provider-independent operation with no network calls; all prior tests pass.

**Status: complete (10 Nov 2026).** Delivered: evidence model, deterministic ranking, chunk/duplicate
deduplication, bounded context builder, per-request source snapshot cache, full-file content-hash
freshness, validation statuses, 21 new tests and the `POST /context` endpoint. Verified with **194
backend tests** and **55 frontend tests**, clean lint/type-check/build, and a real 180-file repository
(2,145 chunks, all 144 parsed files hashed; 103–204 ms targeted contexts, 179 ms for an eight-item
natural-language context). No migration was needed. Deviations: adjacent **symbol** ranges are not
merged (distinct symbols are preserved); exact-snippet dedup is per file; the context API expands
multi-term questions per term for recall while ranking on the full question.

Effort: 1–2 sessions.

### Phase 5.3 — AI-powered codebase understanding (complete)

**Goal:** answer repository questions using only validated Phase 5.2 evidence, a provider-independent
adapter and an explicit privacy gate. Full design:
[PHASE-5.3-ARCHITECTURE.md](PHASE-5.3-ARCHITECTURE.md).

Tasks
1. Server-side AI settings (disabled by default), provider status, per-repository consent and
   configuration fingerprint; no API key in the database or UI.
2. Provider protocol, deterministic mock provider and a bounded OpenAI-compatible transport with
   strict timeouts, retries, response caps and normalized errors.
3. Deterministic intent classification and a grounding bundle that composes Phase 5.2 context,
   graph statistics and validated dependency-edge evidence.
4. Canonical prompt builder, preview hash, final secret scan and provider-call gate.
5. Structured answer parsing, evidence-ID-only citations, fabricated-citation removal and
   evidence-quality confidence wording.
6. `/ai/status`, `/ai/consent`, `/ai/preview` and `/ai/ask` endpoints; AI disabled returns 409 with no
   outbound request.
7. Assistant UI with consent dialog, exact evidence preview, answer/citation rendering and explorer
   deep links. Conversation persistence and streaming are deferred.

Gate
- AI disabled: zero network egress and a 409; missing consent also makes zero provider calls.
- Only validated evidence reaches the provider; secret-shaped questions/evidence never do.
- Every citation resolves to an allowed evidence ID, path and line range; fabricated citations are
  removed and flagged.
- Insufficient evidence returns an explicit status without calling the provider.
- Timeout, rate-limit, auth, 5xx and malformed-output cases are bounded and sanitized.
- All Phase 1–5.2 tests and new AI tests pass; lint, type-check and build stay clean.

**Status: complete.** Stages 1–2 shipped AI configuration and provider validation, a safe status
endpoint, per-repository consent in the existing `settings` table, configuration fingerprints,
consent cleanup on repository deletion, the provider protocol, mock provider, OpenAI-compatible
adapter and hardened standard-library transport. The post-audit hardening also normalizes HTTP
framing errors, rejects invalid/non-finite Retry-After values, binds production detection to trusted
settings, validates API-key header safety, enforces temperature/output policy and adds
concurrency/redirect/HTTP-error coverage. Stages 3–7 were delivered as Phase 6: intent selection,
grounding bundles, the canonical prompt builder, preview hash, structured answer parsing,
evidence-ID-only citation validation, the `/ai/preview` and `/ai/ask` endpoints and the assistant UI.
See [PHASE-5.3-IMPLEMENTATION.md](PHASE-5.3-IMPLEMENTATION.md) and
[PHASE-6-IMPLEMENTATION.md](PHASE-6-IMPLEMENTATION.md).

Effort: 5–6 sessions.

### Phase 5 — Impact analysis (delivered as Phase 7)

**Status: complete (27 November 2026).** Delivered as the Phase 7 reverse/transitive impact feature
on top of the existing `RepositoryGraph`; no second graph or recursive CTE was needed.

Delivered:
1. `GET /api/v1/repos/{id}/impact?path=&symbol_id=&depth=&max_nodes=&max_edges=`.
2. Reverse BFS over resolved local import edges with visited-node cycle safety, deterministic
   ordering, depth/node/edge bounds and generation-aware graph-cache reuse.
3. Direct and indirect dependents with depth, shortest dependency chain, import declarations,
   verified/estimated confidence and explainable scores.
4. Symbol-name matching against existing import declarations and AST symbols, explicitly not a call
   graph; test candidates from path/name and reverse-dependency heuristics, not coverage claims.
5. `/impact` UI with file search, symbol selection, depth control, summary, bounded React Flow
   subgraph, direct/indirect/test lists and source deep links.

Gate
- Direct dependents correct for hand-checked fixtures; transitive depth and cycles bounded.
- No duplicate nodes, deterministic ordering, repository isolation and no absolute path leakage.
- Generation changes invalidate the cached graph; unresolved/external/ambiguous imports are excluded.

Effort: 4 sessions.

### Phase 6 — AI-powered codebase assistant

**Status: complete (26 November 2026).** Implemented the preview and ask workflow on top of Phase 5.1
search, Phase 5.2 context evidence, and Phase 5.3 provider/consent/transport infrastructure.

Delivered:
1. Deterministic intent selection and per-term retrieval; bounded source context.
2. Provider-independent prompt builder with untrusted-evidence separation and final secret scan.
3. Pre-transmission preview with exact messages, selected/excluded evidence, token estimates, provider
   information and consent status.
4. `POST /repos/{id}/ai/preview` and `POST /repos/{id}/ai/ask`.
5. Consent/config/generation revalidation before and after provider execution.
6. Structured answer parsing and backend-only citation resolution; unknown evidence IDs removed.
7. Supported vs inferred claims, evidence-quality confidence wording, insufficient-evidence responses.
8. Session-only follow-up history; no database conversation persistence.
9. Full assistant UI with preview/consent dialog, Markdown/code rendering, citation deep links, loading
   and error states.
10. Backend and frontend tests, full regression, lint, type-check and production build.

Gate
- AI disabled, missing consent, config mismatch and insufficient evidence make zero provider calls.
- Only validated evidence reaches the provider; source is shown in preview before consent.
- Every citation resolves to supplied evidence; model-supplied paths/line numbers are ignored.
- Follow-ups work with bounded client history; stale evidence and generation changes are rejected.
- All previous tests pass; new backend/frontend tests, lint, type-check and build pass.

Effort: 5 sessions.

### Phase 7 — Advanced Code Intelligence: transitive impact

**Status: complete (27 November 2026).**

Delivered:
1. Reverse dependency discovery over resolved local import edges.
2. Bounded transitive traversal with visited-node cycle safety, duplicate elimination, depth/node/edge
   limits and deterministic path/score ordering.
3. Symbol impact by validating a symbol against the selected file and matching existing import
   declaration names; file-level and symbol-name relationships are explicitly distinguished.
4. Potential test candidates from test path/filename heuristics plus reverse-dependency reachability.
5. Explainable per-file impact scores (direct/indirect depth, named imports, verified status, dependent
   count, symbol-name match, test heuristic), labelled as ordering heuristics rather than probabilities.
6. `/api/v1/repos/{id}/impact` and the integrated `/impact` workspace with file search, symbol selection,
   depth control, summary metrics, interactive subgraph, source links and limitations.
7. Backend and frontend tests for direct/transitive discovery, cycles, limits, cross-repo isolation,
   generations, symbols, test candidates, deterministic ranking, rendering, graph selection and errors.
8. Phase 7.1 corrections: self-dependency truncation metadata, ambiguous same-name symbol handling,
   stale-report detection and refresh, transparent score caps, returned-vs-discovered counts and
   propagation/context edge roles.

Gate
- All backend and frontend regression tests pass; lint, type-check and production build pass.
- Static-analysis limitations are documented in the API response, UI and Phase 7 implementation record.

Effort: 4 sessions.

### Phase 8 — Git Change Intelligence

#### Phase 8.1 — Git Intelligence (complete)

**Status: complete (27 November 2026).**

Delivered:
1. Hardened read-only Git runner: absolute executable, argument lists, sanitized environment, config
   overrides, timeouts, bounded stdout/stderr and process-tree termination.
2. Exact-root worktree validation; fake `.git`, non-Git directories, bare repositories, missing Git and
   nested roots handled safely.
3. Status API with branch, HEAD, detached/empty state, dirty counts and limitations.
4. Porcelain v2 changed-file parsing with staged/unstaged/untracked state, additions/deletions, binary
   flags, renames, index state and pagination.
5. Per-file staged/unstaged/working/untracked diffs with old/new line numbers, hunks, binary notices
   and truncation metadata.
6. Bounded recent commit history with changed-file summaries.
7. `/changes` workspace with status header, scope filters, changed-file list, diff viewer, source
   navigation and recent commits.
8. Backend Git tests (including malicious config, timeout, output cap, empty/detached repos) and
   frontend workspace tests.

No migration and no new dependency. Nested-root worktrees are detected but explicitly unsupported.

#### Phase 8.2 — Change Impact Analysis (complete)

**Status: complete (27 November 2026).**

Delivered:
1. `GET /repos/{id}/change-impact` with bounded depth, node, edge and changed-file limits.
2. Changed-file input from the Phase 8.1 status parser, including staged/unstaged/untracked,
   added/modified/deleted/renamed state and preserved rename `old_path`.
3. Tree-sitter symbol comparison between the working tree and `HEAD`, with added/modified/deleted and
   conservative renamed symbols, duplicate-name ambiguity and explicit unavailable/partial reasons.
4. Direct/transitive reverse-import impact from Phase 7 for indexed changed-file seeds, shortest
   dependency chains, cycle groups, verified-versus-estimated confidence and changed-symbol matches.
5. Test suggestions split into reverse-import `discovered` results and path/name `heuristic` results;
   no test is executed and no pass/fail result is claimed.
6. Index freshness detection with `current`, `partially_current`, `stale` and `unavailable`, stale
   file/components, scan state, generation re-check and re-index recommendation. Changed indexed files
   are always content-hashed even when size/mtime are unchanged; full hashing is bounded and an
   unverified budget produces `partially_current` with `content_verified=false`. Freshness is re-run
   after analysis to detect working-tree edits that do not change the generation.
7. `/changes` change-impact panel with freshness banner, changed symbols, direct/transitive impact,
   chains, tests, cycles, links and partial/stale states.
8. Backend regression tests for modified/added/deleted/renamed and untracked files, empty repos,
   stale/unavailable indexes, cycles, duplicates, truncation, isolation, unusual paths and sensitive
   renames; frontend panel and timeout tests.

No migration and no new dependency. Stale or partial analysis is never labelled verified current
impact.

#### Phase 8.3 — Grounded AI Code Review (complete)

**Status: complete (27 November 2026).**

Delivered:
1. `GET /repos/{id}/review/status`, `POST /repos/{id}/review/preview` and
   `POST /repos/{id}/review`.
2. Review input for staged, unstaged and combined working-tree scopes, including added, modified,
   deleted and renamed files plus changed symbols and dependency/test context.
3. Bounded review evidence from changed hunks/symbols, direct/indirect dependents and suggested tests,
   with `HEAD` evidence for deleted files and stable backend evidence IDs.
4. Preview-first provider payloads with exact evidence/messages, no provider call, existing
   per-repository consent, configuration-fingerprint binding and post-provider revalidation.
5. Structured findings with category, severity, confidence, confirmed/potential/recommendation status,
   explanation, impact, remediation, backend-derived location and evidence citations.
6. Server-side citation validation: unknown and cross-repository IDs removed, model paths/line numbers
   ignored, unsupported confirmations downgraded, deterministic finding IDs, bounded findings.
7. `/changes` AI review panel with scope selection, preview dialog, consent acknowledgement, severity
   grouping, evidence links, warnings/limitations and insufficient-evidence states.
8. Backend and frontend tests covering preview, consent, scopes, file states, citations, fabricated
   paths, malformed output, provider errors, stale previews, empty changes, secrets, bounds,
   cross-repository evidence and provider configuration changes.

No migration and no new dependency. Review data is not persisted. No tests are executed and no code is
modified.

#### Phase 8.4 — Review Reports (complete)

**Status: complete (27 November 2026).**

Delivered:
1. `GET /repos/{id}/review/reports/{report_id}?format=markdown|json` download endpoint.
2. Bounded in-memory report cache of validated `reviewed`/`no_findings` results; no SQLite or disk
   persistence.
3. Markdown report with metadata, summary, changed files/symbols, severity-grouped findings,
   classifications, explanations, impact, remediation, citations, dependency impact, tests,
   freshness, warnings and limitations.
4. Versioned JSON schema `1.0` with deterministic structure and explicit unavailable fields.
5. Export revalidation of repository ownership, evidence fingerprints, finding/citation locations,
   changed-file/symbol paths and dependent/test paths; tampered evidence is rejected.
6. Secret detection, absolute-path exclusion, report/finding/count bounds and sanitized filenames.
7. `/changes` export controls with loading/error states, disabled export for non-exportable reviews and
   meaningful download filenames.
8. Backend tests for Markdown/JSON, empty/multi-severity findings, citations, partial/stale/truncated
   states, missing/malformed data, secrets, absolute paths, filename sanitization, bounds, repository
   isolation and tamper rejection; frontend download tests.

No migration and no new dependency. Reports remain in memory for one hour / 100 entries and are never
uploaded or persisted.

Phase 8 is complete.

### Phase 9 — Hardening and release

Tasks
1. Full test pass; add missing tests for every resolver branch and DB query.
2. Performance profiling on a 2,000-file repo; index time and memory recorded.
3. Accessibility pass (focus order, labels, contrast, reduced motion).
4. Empty/error/loading states everywhere; copy review.
5. Documentation refresh; `LICENSE`; screenshots.
6. Optional: `scripts/build.ps1`.

Gate: PRD §8 acceptance criteria all satisfied on a real repository.

Effort: 2 sessions.

**Total estimate:** ~16–22 focused sessions. Phase 3 is the long pole.

---

## 5. Testing strategy

### Backend (pytest)

| Layer | What is tested |
| --- | --- |
| Parsers | Fixture snippets per language → expected symbol names, kinds, line ranges, imports |
| Resolver | Table-driven: specifier + repo layout → expected target/confidence/reason |
| Scanner | Ignore lists, binary detection, size cap, symlink handling, traversal rejection |
| DB | Migrations apply cleanly; cascade deletes; FTS stays in sync; impact CTE correctness |
| API | `TestClient`: status codes, validation errors, path traversal 400s, graph caps |
| Security | Secret redaction patterns; AI context packer refuses deny-listed paths |

Rules: tests use temp directories and in-memory or temp-file SQLite; no test depends on the network;
no test asserts on timing other than coarse upper bounds.

### Frontend (Vitest + Testing Library)

| Layer | What is tested |
| --- | --- |
| `lib/graph` | filtering, layout input shaping, confidence aggregation (pure functions) |
| Components | inspector rendering, filter bar state, empty states, citation links |
| Client | API wrapper error mapping |

React Flow itself is not snapshot-tested (brittle); test the view-model that feeds it.

---

## 6. Working agreements

- Branch per phase; Conventional Commits.
- Every phase gate includes an updated note in `docs/` if reality diverged from the plan.
- No dependency added without a stated reason.
- If a design decision changes, add an ADR — do not silently rewrite history.
- Do not mark a phase gate as passed without running the commands and recording the result.

---

## 7. Definition of done (MVP)

1. PRD §8 criteria verified on a real repository, not a fixture.
2. `pytest` and `vitest run` green locally.
3. No network calls with AI disabled (verified, not assumed).
4. Index time and memory measured and documented on this machine.
5. `README.md` quickstart works from a clean clone on Windows.
6. No untracked secrets, no `data/` committed, `.gitignore` reviewed.

---

## 8. Risks carried forward

| Risk | Owner action |
| --- | --- |
| OneDrive sync churn (R1) | Move folder before Phase 1 |
| Low free RAM (R2) | Cap graph payloads, cap file sizes, avoid Turbopack initially |
| Python 3.14 ecosystem gaps (R3) | Pin versions; 3.13 fallback documented |
| Language pack churn (R4) | Adapter boundary + pinned version |
| TypeScript 7 churn (R5) | Pin 5.9.3 |
| Path/line-ending quirks (R6) | Normalize to POSIX rel paths; `.gitattributes` present |
| Resolution incompleteness (R7) | Confidence model + honest UI copy |
