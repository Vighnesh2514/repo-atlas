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
| `app/` | App Router routes: `/` (repos), `/r/[repoId]` (workspace), `/r/[repoId]/graph`, `/r/[repoId]/impact`, `/r/[repoId]/ask` |
| `components/tree/` | Virtualized, lazily loaded file tree |
| `components/code/` | Read-only code viewer with line anchors and highlighting |
| `components/graph/` | React Flow canvas, custom nodes/edges, filter bar, inspector panel |
| `components/ask/` | Chat surface, citation cards |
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
│   ├── repos.py
│   ├── files.py
│   ├── graph.py
│   ├── search.py
│   ├── impact.py
│   └── ask.py
├── core/                # config, paths, logging, errors
├── db/                  # connection, migrations, repositories (SQL)
├── indexer/             # scan → filter → parse → persist pipeline
├── parsers/             # tree-sitter adapters per language
├── analysis/            # import resolution, graph building, impact queries
└── ai/                  # retrieval, prompt assembly, provider adapters
```

**Layering rule:** `api/` may call services; services may call `db/`, `parsers/`, `analysis/`;
`parsers/` and `analysis/` must not import FastAPI. This keeps the core testable without HTTP.

### 2.3 Indexing pipeline

```
scan ──▶ filter ──▶ read ──▶ parse (Tree-sitter) ──▶ extract ──▶ resolve ──▶ persist ──▶ snapshot
```

| Stage | Detail |
| --- | --- |
| **scan** | Walk the tree with `os.scandir`, never following symlinks out of the repo root. Collect path, size, mtime. |
| **filter** | Deny-list directories; allow-list extensions; skip binary files (NUL byte sniff); skip files > `MAX_FILE_BYTES` (default 1 MB). |
| **read** | Read bytes with a hard cap; detect encoding (`utf-8` → `latin-1` fallback). |
| **parse** | `tree_sitter_language_pack.get_parser(lang)` → AST. Parse failures are recorded, not fatal. |
| **extract** | Per-language query/extractor → symbols, imports, exports, local references, with byte ranges converted to 1-based line/column. |
| **resolve** | Turn module specifiers into repo-relative paths; classify `verified` / `estimated` / `external` / `unresolved`. |
| **persist** | Single SQLite transaction per batch; upsert files, replace symbols/edges for changed files only. |
| **snapshot** | Build the in-memory NetworkX graph for the repo (lazily, on first graph request) and cache it with the index generation number. |

**Incremental rule:** a file is re-parsed only when `content_hash` (SHA-256 of bytes) changes.
Deleted files are tombstoned. `index_runs` records counts for the UI.

**Concurrency:** one indexing worker per process, using a `threading.Lock` + run registry.
Parsing releases the GIL in Tree-sitter, so a thread pool of `min(4, cpu_count)` is safe.
SQLite writes are serialized. **No background job system** (ADR-8).

### 2.4 Graph model

- **Nodes:** files (primary). Symbols are shown inside a node's inspector; symbol-level graphs are a
  post-MVP toggle.
- **Edges:** `imports` (file → file), plus optional `imports_symbol`, `extends`, `implements`.
- **Storage:** rows in `edges`; NetworkX is a **computed view**, not a datastore.
- **Layout:** deterministic, computed client-side (ADR-7).

### 2.5 AI assistant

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
GET  /api/v1/health                  liveness + public service identity        (Phase 1)
POST /api/v1/repos                   register path, validate, no parsing
POST /api/v1/repos/{id}/index        start run (202 + run id)
GET  /api/v1/repos/{id}/index/status poll or SSE progress
GET  /api/v1/repos/{id}/tree         lazy directory listing
GET  /api/v1/repos/{id}/graph        nodes + edges (paged/filtered server-side)
GET  /api/v1/repos/{id}/impact       inbound dependents + confidence
POST /api/v1/repos/{id}/ask          SSE stream of answer tokens + citations
```

All endpoints live under the versioned `/api/v1` prefix. Non-`/api` FastAPI surfaces
(`/api/docs`, `/api/openapi.json`) are documented separately and expose no configuration.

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

## 5. Performance budget

| Operation | Budget | Approach |
| --- | --- | --- |
| Directory listing (1 dir) | < 50 ms | `scandir`, no recursive walk |
| File open (≤ 1 MB) | < 100 ms | single read, no re-parse on the request path |
| Index 2,000 files | < 60 s | 4 threads, per-file isolation, batched commits |
| Incremental re-index (no changes) | < 5 s | hash + mtime short-circuit |
| Graph payload (1,000 nodes) | < 1 MB | compact arrays, server-side filter, no per-node metadata |
| Impact query (3 hops) | < 100 ms | recursive CTE with `depth` guard and indexes |

Memory guards: stream Directory scans; never load a whole repo into memory; cap file size at 1 MB
by default; cap graph response at 5,000 nodes with a "narrow your filters" state.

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
│  │  │  └─ ai/           # retrieval, prompting, providers
│  │  └─ tests/
│  │     ├─ fixtures/     # tiny sample repos
│  │     ├─ unit/
│  │     └─ integration/
│  └─ web/
│     ├─ app/
│     ├─ components/{tree,code,graph,ask,ui}/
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
