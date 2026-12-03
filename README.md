# RepoAtlas

**Visual Codebase Intelligence** — a local-first tool for understanding unfamiliar codebases.

RepoAtlas indexes a local repository, parses its source with Tree-sitter, and lets you browse
structure, symbols, imports, call graphs, test impact and imported coverage evidence. Repository
indexing and static analysis run on this machine; source-derived evidence reaches a remote AI
provider only when a provider is enabled and you explicitly grant per-repository consent.

> **Status: v1.0 — portfolio release.** RepoAtlas provides incremental indexing, architecture and
> impact analysis, function-level call graphs, static test impact, aggregate runtime coverage,
> read-only Git intelligence, and preview-first grounded AI assistance. Tests and repository scripts
> are never executed by these workflows.

---

## What works today

| Capability | Status |
| --- | --- |
| Repository Explorer | ✅ Import a local folder, scan structure, browse folders and files |
| Git Changes | ✅ Read-only status, staged/unstaged/untracked diffs and bounded history |
| Change Impact | ✅ Changed symbols, direct/transitive dependents, chains, test suggestions and freshness |
| AI Code Review | ✅ Preview-first, consented reviews with evidence-validated structured findings |
| Review Reports | ✅ Validated Markdown and versioned JSON export from completed reviews |
| Settings & About | ✅ Installation, backend, AI, indexing, privacy and limitation status |
| Source viewer | ✅ Syntax highlighting, line numbers, read-only, parse status |
| Code Intelligence | ✅ AST symbols, parameters, imports, exports, resolution status |
| Function Call Graph | ✅ Same-file/cross-file calls, methods, constructors, recursion, call sites and unresolved calls |
| Function Impact | ✅ Direct/transitive callers, chains, affected files and conservative explanations |
| Test Discovery | ✅ pytest/unittest and explicit Jest/Vitest/Mocha-style test declarations |
| Test Impact | ✅ Static test→function mapping, direct/transitive affected tests, uncovered changed functions |
| Change Risk | ✅ Explainable LOW/MEDIUM/HIGH/INSUFFICIENT_EVIDENCE rules from callers, tests and unresolved calls |
| Runtime Coverage | ✅ Import coverage.py/Cobertura XML and LCOV; map executed/uncovered lines to functions |
| Coverage Freshness | ✅ CURRENT, STALE, PARTIALLY_MATCHED and UNKNOWN_REVISION evidence states |
| Coverage-aware Impact | ✅ Runtime evidence combined with static tests and deterministic risk |
| Symbol navigation | ✅ Outline, nested methods, repo-wide symbol search, jump-to-line highlight |
| Dependency resolution | ✅ Relative/package imports, tsconfig aliases, Python modules, explicit statuses |
| File search | ✅ Case-insensitive search by file name or path |
| Source search | ✅ Filename, path, AST symbol and FTS5 code search with exact snippets |
| Secure evidence | ✅ Validated, repository-contained line ranges; stale/deleted detection |
| Context preparation | ✅ Deterministic ranking, deduplication, hash-validated evidence, explicit budgets |
| AI config & consent | ✅ Disabled by default; provider validation, status and per-repository consent |
| AI provider transport | ✅ Mock + OpenAI-compatible adapters, hardened stdlib transport |
| AI assistant | ✅ Preview, consent, grounded answers, citations and follow-up questions |
| Visual Architecture | ✅ Interactive React Flow graph, filters, search, neighborhoods, statistics |
| Impact Analysis | ✅ Reverse/transitive dependencies, depth, cycles, symbol matches and test candidates |

## Design principles

1. **Local-first.** Indexing and parsing never leave the machine.
2. **Evidence over guesses.** Every dependency edge carries a status, confidence and reason.
3. **Boring infrastructure.** SQLite, the local filesystem, and one Python process. No Docker, Redis, Postgres or vector database.
4. **Consent before egress.** Source code is only sent to an AI provider when you explicitly configure and enable one.

## Stack

**Frontend** — Next.js 16.4.5 (App Router, Turbopack), React 19.3.1, TypeScript 5.9.3,
Tailwind CSS 4.3.5, `prism-react-renderer` 2.4.1, React Flow (`@xyflow/react` 12.12.1, Phase 4),
Vitest 5.1.0
**Backend** — Python 3.14, FastAPI 0.162.2, Pydantic 2.14.3, Uvicorn 0.54.0, SQLite 3.50.4,
**Tree-sitter 0.26.1** + **tree-sitter-language-pack 1.25.0**, **NetworkX 3.7** (computed graph view)

## Requirements

- Windows 11 (developed and verified there), Node.js ≥ 20.9 (tested on 22.19.0), Git
- Python 3.14 via the `py` launcher. `python` is **not** on `PATH` on this machine.

## Setup

```powershell
cd C:\dev\repo-atlas

# Backend
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r apps\api\requirements-dev.txt

# Frontend (npm workspaces, run from the repository root)
npm install
```

Optional configuration — copy the examples; the defaults work without them:

```powershell
Copy-Item apps\api\.env.example apps\api\.env
Copy-Item apps\web\.env.example apps\web\.env.local
```

| Variable | Where | Default | Purpose |
| --- | --- | --- | --- |
| `BACKEND_API_URL` | `apps/web/.env.local` | `http://127.0.0.1:8000` | Origin Next proxies `/api/*` to |
| `REPO_ATLAS_ENV` | `apps/api/.env` | `development` | Environment label |
| `REPO_ATLAS_LOG_LEVEL` | `apps/api/.env` | `INFO` | Log verbosity |
| `REPO_ATLAS_DATA_DIR` | `apps/api/.env` | `<repo>/data` | SQLite + cache location |
| `REPO_ATLAS_MAX_FILE_BYTES` | `apps/api/.env` | `1048576` | Scan/read/parse size ceiling |
| `REPO_ATLAS_MAX_FILES` | `apps/api/.env` | `50000` | Files stored per repository |
| `REPO_ATLAS_MAX_DEPTH` | `apps/api/.env` | `32` | Directory recursion depth |
| `REPO_ATLAS_EXCLUDE_DIRS` | `apps/api/.env` | — | Extra folder names to exclude |
| `REPO_ATLAS_GRAPH_MAX_NODES` | `apps/api/.env` | `150` | Overview node limit |
| `REPO_ATLAS_GRAPH_MAX_EDGES` | `apps/api/.env` | `300` | Overview edge limit |
| `REPO_ATLAS_GRAPH_NEIGHBORHOOD_NODES` | `apps/api/.env` | `50` | Neighborhood node limit |
| `REPO_ATLAS_GRAPH_NEIGHBORHOOD_EDGES` | `apps/api/.env` | `100` | Neighborhood edge limit |
| `REPO_ATLAS_GIT_EXECUTABLE` | `apps/api/.env` | `git` | Trusted Git executable path/name |
| `REPO_ATLAS_GIT_TIMEOUT_SECONDS` | `apps/api/.env` | `10` | Per-command Git timeout |
| `REPO_ATLAS_GIT_MAX_OUTPUT_BYTES` | `apps/api/.env` | `1048576` | Bounded Git stdout |
| `REPO_ATLAS_GIT_MAX_DIFF_BYTES` | `apps/api/.env` | `512000` | Per-file diff cap |
| `REPO_ATLAS_GIT_MAX_FILES` | `apps/api/.env` | `200` | Changes page size cap |
| `REPO_ATLAS_GIT_MAX_COMMITS` | `apps/api/.env` | `50` | History limit cap |
| `REPO_ATLAS_AI_ENABLED` | `apps/api/.env` | `false` | Master AI switch |
| `REPO_ATLAS_AI_PROVIDER` | `apps/api/.env` | `none` | `none`, `mock`, `openai_compatible` |
| `REPO_ATLAS_AI_MODEL` | `apps/api/.env` | — | Provider model id |
| `REPO_ATLAS_AI_BASE_URL` | `apps/api/.env` | — | Provider endpoint (not returned by APIs) |
| `REPO_ATLAS_AI_API_KEY` | `apps/api/.env` | — | Environment-only key; never stored/returned/logged |
| `REPO_ATLAS_ALLOWED_ORIGINS` | API process environment | local frontend origins | Exact comma-separated origins allowed for browser mutations; default ports are 3000 |

## Run

The supported launch commands bind both services to loopback only. The API has no authentication;
do not expose it to a LAN or public network. FastAPI middleware cannot prevent a direct Uvicorn
invocation from overriding its socket host.

```powershell
# Terminal 1 — API on http://127.0.0.1:8000
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --host 127.0.0.1 --reload --port 8000 --app-dir apps\api

# Terminal 2 — web on http://127.0.0.1:3000
npm run dev
```

Or start both from one script (Ctrl+C stops both):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1
```

If you run the frontend on a different port, set `REPO_ATLAS_ALLOWED_ORIGINS` for the API to its
exact origin (for example, `http://127.0.0.1:3001`). The E2E launcher configures its temporary
frontend origin automatically. This origin check is not authentication; local processes can still
call the unauthenticated API.

Open <http://127.0.0.1:3000>, go to **Repositories**, import a folder, then open it. The **Symbols**
tab in the explorer shows the current file's outline and searches symbols across the repository;
clicking one jumps to its exact line range. File search matches names and paths; the search API also
supports symbol and FTS5 source-code modes with secure line-range evidence. The **Architecture Map**
renders the dependency graph, supports folder/language filters, search, node/edge inspection, and
node-neighborhood expansion. The **AI Assistant** retrieves validated evidence, shows a review dialog
before any source is sent, and returns citations that open the exact file and line range. The
**Impact Analysis** workspace traces resolved reverse imports from a file or symbol, including
transitive dependents, dependency depth, cycles, symbol-name import matches and potential test
candidates. Reports label partial counts, mark ambiguous symbol-name matches and warn when a
repository generation change makes the displayed report stale.

The **Function Graph** workspace lists functions and methods, shows resolved direct callers and
callees with exact call-site lines, navigates between related functions, opens source at the call
site, and keeps unresolved dynamic calls visibly separate. Its call-impact panel follows reverse
resolved call edges to report direct and transitive potential callers and affected files. Static
call relationships indicate potential impact, not proof of runtime execution. Named/aliased/default
imports, namespace-qualified calls, `self`/`this` method calls, constructors and recursion are
resolved where the AST and import bindings make the target unambiguous; dynamic dispatch,
reflection, callbacks and runtime-generated calls remain unresolved.

The **Test Impact** workspace discovers pytest/unittest functions and explicit
`describe`/`it`/`test` declarations, maps each test to production functions through resolved call
edges, and reports direct/transitive potential coverage with supporting chains and call sites. A
function view shows potentially affected tests and a deterministic risk explanation; the Git view
compares changed functions with HEAD, prioritizes tests, and lists changed functions with no detected
tests. Tests are never executed and no result is claimed. Dynamic calls, unresolved imports,
reflection and runtime-generated tests may hide relationships, so all mappings are labelled static
potential coverage.

The **Coverage Evidence** workspace imports coverage.py/Cobertura-compatible XML and LCOV reports
without executing tests. It validates and previews the report, maps report paths only inside the
registered repository, stores normalized line/file/function evidence, and exposes repository, file
and function summaries. Runtime line coverage is shown separately from static potential tests.
Freshness is derived from index generation, matched content hashes and Git revision, so an old report
is never silently treated as current. Coverage-aware Git impact combines changed functions, static
tests, runtime coverage and deterministic risk. Aggregate line coverage does not identify which
individual test executed a function and does not prove assertion quality, branch correctness or
behavioural correctness.

The **Git Changes** workspace inspects an exact-root Git worktree without modifying it: current
branch/HEAD, staged and unstaged changes, untracked files, bounded unified diffs and recent local
commits. Git commands run with a sanitized environment, explicit argument lists, timeouts and output
limits. Git metadata must stay inside the registered root; nested roots, linked worktrees and external
gitdirs/alternates are rejected.

The **Change Impact** panel in `/changes` compares working-tree symbols with `HEAD`, finds direct and
transitive reverse-import dependents across the last indexed graph, shows shortest dependency chains
and suggests tests from reverse imports and path/name heuristics. It never executes tests or claims a
test passed. An explicit freshness state (`current`, `partially_current`, `stale`, `unavailable`)
explains when the AST/graph snapshot is older than the working tree and offers re-indexing. Changed
indexed files are always content-hashed even when size and mtime are unchanged; full verification is
bounded, and an exceeded budget is reported as partially current rather than claimed current.

The **AI Code Review** panel in `/changes` reviews staged, unstaged or combined changes using only
backend-selected source evidence, dependency context and test suggestions. Preview shows the exact
provider payload and never transmits source. The configured provider is called only after explicit
consent and preview confirmation. Findings are parsed and validated server-side: the backend derives
file/line locations from evidence IDs, rejects unknown or cross-repository citations, downgrades
unsupported confirmed claims, and never trusts model-supplied paths. Findings are grouped by severity
and distinguished as confirmed, potential or recommendation. No tests are executed and no review data
is persisted.

Completed reviews can be exported as validated Markdown or versioned JSON. Export revalidates the
cached review's evidence IDs, repository ownership, paths and line ranges, then renders findings,
changed files/symbols, dependency impact, tests, freshness, warnings and limitations without source
snippets or absolute paths. Reports are generated only for validated reviews, are held in a bounded
in-memory cache, and are never uploaded or persisted by RepoAtlas.

### AI assistant configuration

AI is disabled by default. Set the provider variables in `apps/api/.env` and restart the API:

```dotenv
# OpenAI-compatible provider
REPO_ATLAS_AI_ENABLED=true
REPO_ATLAS_AI_PROVIDER=openai_compatible
REPO_ATLAS_AI_MODEL=your-model-id
REPO_ATLAS_AI_BASE_URL=https://your-provider.example/v1
REPO_ATLAS_AI_API_KEY=your-key
```

```dotenv
# Ollama through its OpenAI-compatible endpoint (no API key needed for loopback)
REPO_ATLAS_AI_ENABLED=true
REPO_ATLAS_AI_PROVIDER=openai_compatible
REPO_ATLAS_AI_MODEL=llama3.2
REPO_ATLAS_AI_BASE_URL=http://127.0.0.1:11434/v1
```

`REPO_ATLAS_AI_TIMEOUT_SECONDS`, `REPO_ATLAS_AI_MAX_CONTEXT_TOKENS`,
`REPO_ATLAS_AI_MAX_OUTPUT_TOKENS`, `REPO_ATLAS_AI_TEMPERATURE` and `REPO_ATLAS_AI_MAX_RETRIES`
control the request budget. The mock provider is for development and tests only and is rejected in
production. After changing provider configuration, grant consent again for each repository.

See [docs/PHASE-6-IMPLEMENTATION.md](docs/PHASE-6-IMPLEMENTATION.md) for the preview/ask workflow and
security details.

API docs: <http://127.0.0.1:8000/api/docs>

## API

All endpoints are under `/api/v1`. Errors use one envelope:
`{"error": {"code", "message", "details?"}}`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness + public service identity |
| POST | `/repos` | Register a local repository |
| GET | `/repos` | List registered repositories |
| GET | `/repos/{id}` | Details, counts, symbol/import/dependency totals |
| DELETE | `/repos/{id}` | Remove from RepoAtlas (never touches disk) |
| POST | `/repos/{id}/index` | Run full indexing (structure + parsing), 202 |
| GET | `/repos/{id}/index` | Latest run with structure and parse progress |
| GET | `/repos/{id}/tree?path=` | One directory level |
| GET | `/repos/{id}/git/status` | Read-only Git branch, HEAD, detached/empty state and change counts |
| GET | `/repos/{id}/git/changes` | Staged/unstaged/untracked changed files with pagination |
| GET | `/repos/{id}/git/diff?path=&scope=` | Bounded unified diff or untracked preview |
| GET | `/repos/{id}/git/commits` | Bounded recent local commits and changed-file summaries |
| GET | `/repos/{id}/file?path=` | Read a source file + parse metadata |
| GET | `/repos/{id}/search?q=` | File/symbol/code search (`type`, `language`, `directory`, `page`, `page_size`) |
| GET | `/repos/{id}/evidence?path=&start_line=&end_line=` | Validated source line range with staleness metadata |
| POST | `/repos/{id}/context` | Ranked, deduplicated, hash-validated evidence within a context budget |
| GET | `/repos/{id}/ai/status` | AI enabled/provider/consent status (no secrets) |
| POST | `/repos/{id}/ai/consent` | Grant per-repository AI consent bound to config fingerprint |
| DELETE | `/repos/{id}/ai/consent` | Revoke per-repository AI consent |
| POST | `/repos/{id}/ai/preview` | Preview evidence, prompt, provider, budgets and consent; no transmission |
| POST | `/repos/{id}/ai/ask` | Ask a grounded question and return validated citations |
| GET | `/repos/{id}/symbols` | `path`/`q`/`kind`/`limit` filters |
| GET | `/repos/{id}/imports?path=` | Imports and re-exports declared by a file |
| GET | `/repos/{id}/dependencies?path=&direction=` | Outbound/inbound edges + status summary |
| GET | `/repos/{id}/intelligence` | Parsing statistics, errors, latest run |
| GET | `/repos/{id}/graph` | Bounded graph overview + statistics (`directory`, `language`, `ext`, `q`, `max_nodes`, `max_edges`) |
| GET | `/repos/{id}/graph/statistics` | NetworkX-derived statistics |
| GET | `/repos/{id}/graph/nodes` | Paged nodes with filters |
| GET | `/repos/{id}/graph/edges` | Paged resolved edges |
| GET | `/repos/{id}/graph/search?q=` | Node search |
| GET | `/repos/{id}/graph/nodes/{file_id}` | Node details, incoming/outgoing lists |
| GET | `/repos/{id}/graph/neighborhood` | Selected node neighborhood (`file_id`, `depth`, `direction`) |
| GET | `/repos/{id}/impact` | Bounded reverse/transitive impact (`path`, optional `symbol_id`, `depth`) |
| GET | `/repos/{id}/functions` | Function/method list and search (`q`, `path`, `kind`, `limit`, `offset`) |
| GET | `/repos/{id}/functions/{symbol_id}` | Function identity, file metadata and call counts |
| GET | `/repos/{id}/functions/{symbol_id}/graph` | Resolved call neighbourhood + unresolved call sites (`depth`, `direction`, limits, `generation`) |
| GET | `/repos/{id}/functions/{symbol_id}/impact` | Direct/transitive callers, chains and affected files (`depth`, `max_nodes`, `generation`) |
| GET | `/repos/{id}/tests` | Discovered tests with search/paging (`q`, `framework`, `limit`, `offset`, `generation`) |
| GET | `/repos/{id}/tests/{test_id}` | Test details and directly/transitively exercised functions |
| GET | `/repos/{id}/functions/{symbol_id}/tests` | Potential tests and risk for a function (`depth`, `generation`) |
| POST | `/repos/{id}/tests/impact` | Multi-function test impact, uncovered functions and risk (`function_ids`, `depth`) |
| GET | `/repos/{id}/tests/git-impact` | Changed functions → tests, uncovered functions, freshness and risk |
| POST | `/repos/{id}/coverage/preview` | Validate/preview an XML or LCOV report without importing |
| POST | `/repos/{id}/coverage/import` | Confirm and import aggregate coverage evidence |
| GET | `/repos/{id}/coverage` | Imported reports and active report |
| GET | `/repos/{id}/coverage/summary` | Active/selected report summary and freshness |
| GET | `/repos/{id}/coverage/files` | Paged matched/unmatched file evidence |
| GET | `/repos/{id}/coverage/files/{file_id}` | Lines and function coverage for a file |
| GET | `/repos/{id}/coverage/functions/{symbol_id}` | Runtime coverage + static potential tests |
| POST | `/repos/{id}/coverage/impact` | Coverage-aware multi-function test impact |
| GET | `/repos/{id}/coverage/git-impact` | Coverage-aware changed-function impact |
| GET | `/repos/{id}/change-impact` | Changed symbols, dependency impact, chains, tests and freshness |
| GET | `/repos/{id}/review/status` | AI review capabilities, consent and configuration status |
| POST | `/repos/{id}/review/preview` | Exact review payload/evidence preview; no provider call |
| POST | `/repos/{id}/review` | Explicitly previewed, consented review execution |
| GET | `/repos/{id}/review/reports/{report_id}?format=` | Validated Markdown or JSON report download |
| GET | `/fs/roots`, `/fs/directories` | Folder-picker listing (directory names only) |

`POST/GET /repos/{id}/scan` remain as hidden aliases for the Phase 2 frontend contract.

## Test and build

```powershell
# Backend
cd apps\api
..\..\.venv\Scripts\python.exe -m pytest

# Frontend
npm test
npm run lint
npm run typecheck
npm run build

# Browser E2E (first run: install Chromium only)
npm run test:e2e:install
npm run test:e2e
npm run test:e2e:ai
```

### Browser end-to-end tests (Playwright)

The browser suite exercises the real stack: Chromium → Next.js → Next.js `/api` rewrite →
FastAPI → isolated SQLite → repository scanner → read-only Git inspection. No API responses are
mocked.

Prerequisites: Node 22, the project `.venv` with `pip install -r apps\api\requirements-dev.txt`,
Git on `PATH`, and Chromium (`npm run test:e2e:install`). No external AI provider or key is needed.

`npm run test:e2e` runs `scripts/e2e.mjs`, which:

1. creates a temporary E2E root and an isolated `REPO_ATLAS_DATA_DIR`;
2. picks two free loopback ports (never 3000 or 8000);
3. builds Next.js into `apps/web/.next-e2e` with the E2E API origin and verifies the generated
   `/api/:path*` rewrite manifest points at that exact port;
4. starts one Uvicorn process (no reload) and one production `next start` process on `127.0.0.1`;
5. runs Playwright with one Chromium worker, then stops both process trees and removes the
   temporary data.

The normal `apps/web/.next` build directory is never used by E2E, so `npm run dev` can keep
running. `npm run test:e2e:ui` opens Playwright UI mode with the same isolated servers.

Set `E2E_KEEP_DATA=1` to retain the temporary root for debugging (the orchestrator prints its
path; API/web logs are in `api.log`/`web.log`). Pin ports with `E2E_API_PORT` / `E2E_WEB_PORT`.
Use `npm run typecheck:e2e` for the E2E TypeScript project. `npm test` remains unit-only.
`npm run test:e2e:signal` runs the startup-cancellation regression for API and web startup.

AI is deliberately forced to `REPO_ATLAS_AI_PROVIDER=mock` with an empty base URL and API key.
The standard `npm run test:e2e` suite verifies consent/preview behavior and the safe
`insufficient_evidence` result without external provider access. `npm run test:e2e:ai` additionally
starts the token-gated loopback AI stub and exercises assistant grounding, review findings, exports,
provider failures, timeouts and the stub request lifecycle. Neither suite calls an external provider.

Safety and isolation: the data directory is validated to be inside the temporary E2E root, the
real `data/` directory is never used, and servers are never reused. Git fixture commands strip
inherited `GIT_*` variables before running. A browser HTTP request guard fails the suite on any
non-loopback browser request; it is **not** a backend network sandbox and does not observe
server-side egress. Git fixture content, identity and dates are deterministic, but repository
names and temporary paths differ per run. The serial workflow tests intentionally share one
repository and state in order; independent specs create and clean up their own repositories.

## Repository layout

```
repo-atlas/
├─ apps/
│  ├─ web/                 # Next.js frontend
│  │  ├─ app/              # App Router routes
│  │  ├─ components/       # layout, dashboard, repositories, explorer, code, system, ui
│  │  ├─ lib/              # api clients, hooks, formatting, navigation
│  │  ├─ styles/           # Tailwind v4 theme + globals
│  │  └─ tests/            # Vitest + Testing Library
│  └─ api/                 # FastAPI backend
│     ├─ app/
│     │  ├─ api/           # versioned routers
│     │  ├─ analysis/      # import resolver, tsconfig, NetworkX graph
│     │  ├─ core/          # config, paths, security, logging
│     │  ├─ db/            # connection, session, migrations
│     │  ├─ indexer/       # scanner, chunk indexer, parse phase, orchestration
│     │  ├─ parsers/       # Tree-sitter adapters (Python, JS, TS/TSX)
│     │  └─ services/      # repository, intelligence, search, evidence, context read models
│     └─ tests/
├─ data/                   # Local SQLite database + caches (git-ignored)
├─ docs/                   # PRD, architecture, database, plan, security, phase records
├─ e2e/                    # Playwright fixtures, support and specs
│  ├─ fixtures/            # env guards, test base, deterministic Git repo
│  ├─ specs/               # workflow, reliability, security and settings suites
│  └─ support/             # API helpers and shared selectors
├─ scripts/                # dev.ps1, e2e.mjs
└─ playwright.config.ts    # Chromium, one worker, trace/screenshot on failure
```

## Known limitations

- Static analysis cannot resolve dynamic dispatch, reflection, callbacks, monkey-patching or runtime-generated code. Unresolved calls are shown as unresolved, not guessed.
- Test Impact is static potential coverage. Tests are never executed, and a selected test is not guaranteed to fail or pass.
- Imported aggregate line coverage does not identify which individual test executed a function. It also does not prove assertion quality, branch correctness or behavioural correctness.
- Coverage import supports coverage.py/Cobertura-compatible XML and LCOV only. Reports above 5 MB, unsupported formats, external absolute paths and traversal paths are rejected or unmatched.
- Coverage evidence becomes stale after source changes; freshness is shown explicitly and stale evidence is not silently remapped as current.
- Git intelligence is read-only and supports exact-root worktrees. Nested/linked worktrees are rejected.
- AI features are disabled by default. Remote provider use requires backend configuration and explicit per-repository consent. Mock-provider E2E runs do not call external services.
- Review results and report exports are short-lived. A completed review is restored in the current browser tab, but server-side export expires after one hour or an API restart.
- Large repositories are bounded by configurable file, graph, traversal and response limits. RepoAtlas is designed for practical local repositories, not arbitrary monorepos of unbounded size.

## Troubleshooting

- **API unavailable:** start the backend with the documented Uvicorn command and confirm `http://127.0.0.1:8000/api/v1/health`.
- **Port/origin error:** the browser must use the documented loopback origin. Set `REPO_ATLAS_ALLOWED_ORIGINS` only when using a different local frontend port.
- **Repository import fails:** use an absolute local folder path. Credential files and binary/generated files are excluded by design.
- **Scan appears stuck:** inspect the Repositories workspace for live progress and cancellation. After a backend restart, interrupted runs are reconciled to failed; re-index to recover.
- **AI unavailable:** configure a provider in the backend environment, enable AI, then grant per-repository consent. API keys are never displayed in the UI.
- **Report export expired:** run the review again; review reports are intentionally not persisted as a history.
- **Coverage unmatched:** confirm the report was generated from the same repository revision and uses repository-relative or in-repository absolute paths. Unmatched files are reported, not read from disk.
- **Stale results:** re-index or refresh Git changes. Stale coverage, impact and review results are labelled and should not be treated as current.

## Documentation

- [docs/PRD.md](docs/PRD.md) — requirements, scope, acceptance criteria
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — components, data flow, ADRs
- [docs/DATABASE.md](docs/DATABASE.md) — schema and query patterns
- [docs/DEVELOPMENT_PLAN.md](docs/DEVELOPMENT_PLAN.md) — historical implementation notes and setup
- [docs/SECURITY.md](docs/SECURITY.md) — threat model and secret handling
- [docs/PHASE-0-AUDIT.md](docs/PHASE-0-AUDIT.md) — environment audit and risks
- [docs/PHASE-1-IMPLEMENTATION.md](docs/PHASE-1-IMPLEMENTATION.md) — Phase 1 build record
- [docs/PHASE-2-IMPLEMENTATION.md](docs/PHASE-2-IMPLEMENTATION.md) — Phase 2 build record
- [docs/PHASE-3-IMPLEMENTATION.md](docs/PHASE-3-IMPLEMENTATION.md) — Phase 3 build record
- [docs/PHASE-4-IMPLEMENTATION.md](docs/PHASE-4-IMPLEMENTATION.md) — Phase 4 build record
- [docs/PHASE-5.1-IMPLEMENTATION.md](docs/PHASE-5.1-IMPLEMENTATION.md) — Phase 5.1 build record
- [docs/PHASE-5.2-IMPLEMENTATION.md](docs/PHASE-5.2-IMPLEMENTATION.md) — Phase 5.2 build record
- [docs/PHASE-5.3-ARCHITECTURE.md](docs/PHASE-5.3-ARCHITECTURE.md) — Phase 5.3 architecture
- [docs/PHASE-5.3-IMPLEMENTATION.md](docs/PHASE-5.3-IMPLEMENTATION.md) — Phase 5.3 Stages 1–2 build record
- [docs/PHASE-6-IMPLEMENTATION.md](docs/PHASE-6-IMPLEMENTATION.md) — Phase 6 AI assistant build record
- [docs/PHASE-7-IMPLEMENTATION.md](docs/PHASE-7-IMPLEMENTATION.md) — Phase 7 transitive impact build record
- [docs/PHASE-8.1-IMPLEMENTATION.md](docs/PHASE-8.1-IMPLEMENTATION.md) — Phase 8.1 Git intelligence build record
- [docs/PHASE-8.2-IMPLEMENTATION.md](docs/PHASE-8.2-IMPLEMENTATION.md) — Phase 8.2 change impact build record
- [docs/PHASE-8.3-IMPLEMENTATION.md](docs/PHASE-8.3-IMPLEMENTATION.md) — Phase 8.3 grounded AI review build record
- [docs/PHASE-8.4-IMPLEMENTATION.md](docs/PHASE-8.4-IMPLEMENTATION.md) — Phase 8.4 review report build record

## License

MIT License. See [LICENSE](LICENSE). Copyright (c) 2026 RepoAtlas contributors.
