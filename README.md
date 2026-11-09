# RepoAtlas

**Visual Codebase Intelligence** — a local-first tool for understanding unfamiliar codebases.

RepoAtlas indexes a local Git repository, extracts its real structure with Tree-sitter, renders an
interactive dependency graph, and answers questions about the code while citing the exact files and
lines it used.

> **Status: Phase 1 — foundation complete.** The FastAPI backend and the Next.js dashboard run and
> communicate. Repository import, parsing and graph features are **not implemented yet** and are
> labelled as such in the UI.
> See [docs/PHASE-0-AUDIT.md](docs/PHASE-0-AUDIT.md) for the environment audit.

---

## What it will do

| Capability | Description |
| --- | --- |
| Repository Explorer | Import a local Git repository, browse folders and files, view source. *(Phase 2)* |
| Code Intelligence | Syntax-aware extraction of functions, classes, imports and relationships for JS, TS and Python. *(Phase 3)* |
| Visual Architecture | Interactive, filterable file dependency graph (React Flow). *(Phase 4)* |
| AI Assistant | Ask questions grounded in indexed source, with file/line citations. *(Phase 6)* |
| Impact Analysis | Show which files and symbols depend on a selected file, with verified vs estimated labels. *(Phase 5)* |

## What exists today (Phase 1)

- FastAPI application with a versioned API (`/api/v1`), structured JSON logging, uniform error
  envelopes, request correlation ids and security headers.
- SQLite schema created and migrated automatically at startup (`data/atlas.db`).
- Next.js 16 dashboard: sidebar navigation, overview metrics, honest placeholders for future
  sections, and a live backend connection card with loading / success / failure states.
- Same-origin proxy: the browser calls `/api/*`, Next forwards to FastAPI. The backend origin lives
  in exactly one place (`BACKEND_API_URL`).
- Verified: backend tests, frontend tests, lint, type-check, production build, and a proxied health
  check.

## Design principles

1. **Local-first.** Indexing and parsing never leave the machine.
2. **Evidence over guesses.** Every future graph edge carries a confidence level; estimates are labelled.
3. **Boring infrastructure.** SQLite, the local filesystem, and one Python process. No Docker, Redis, Postgres or vector database.
4. **Consent before egress.** Source code is only sent to an AI provider when you explicitly configure and enable one.

## Stack

**Frontend** — Next.js 16.4.5 (App Router, Turbopack), React 19.3.1, TypeScript 5.9.3,
Tailwind CSS 4.3.5, React Flow (`@xyflow/react` 12.12.1, reserved for Phase 4), Vitest 5.1.0
**Backend** — Python 3.14, FastAPI 0.162.2, Pydantic 2.14.3, Uvicorn 0.54.0, SQLite 3.50.4
**Planned** — Tree-sitter, NetworkX (Phase 3+)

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
| `REPO_ATLAS_LOG_JSON` | `apps/api/.env` | `true` | JSON logs vs. text |
| `REPO_ATLAS_DATA_DIR` | `apps/api/.env` | `<repo>/data` | SQLite + cache location |

## Run

Both services bind to loopback only.

```powershell
# Terminal 1 — API on http://127.0.0.1:8000
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --port 8000 --app-dir apps\api

# Terminal 2 — web on http://127.0.0.1:3000
npm run dev
```

Or start both from one script (Ctrl+C stops both):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1
```

Verify:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
# status service         version
# ------ -------         -------
# ok     repo-atlas-api  0.1.0
```

The dashboard at <http://127.0.0.1:3000> shows the same service name and version once the proxy
health check succeeds.

API docs: <http://127.0.0.1:8000/api/docs>

## Test and build

```powershell
# Backend
cd apps\api; python -m pytest

# Frontend
npm test
npm run lint
npm run typecheck
npm run build
```

## Repository layout

```
repo-atlas/
├─ apps/
│  ├─ web/                 # Next.js frontend (thin client)
│  │  ├─ app/              # App Router routes
│  │  ├─ components/       # layout, dashboard, system, ui (+ tree/code/graph/ask for later)
│  │  ├─ lib/              # api client, hooks, navigation, utils
│  │  ├─ styles/           # Tailwind v4 theme + globals
│  │  └─ tests/            # Vitest + Testing Library
│  └─ api/                 # FastAPI backend (all filesystem + parsing work)
│     ├─ app/{api,core,db,indexer,parsers,analysis,ai}/
│     └─ tests/
├─ data/                   # Local SQLite database + caches (git-ignored)
├─ docs/                   # PRD, architecture, database, plan, security, audit
└─ scripts/                # dev.ps1
```

## Documentation

- [docs/PRD.md](docs/PRD.md) — requirements, scope, acceptance criteria
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — components, data flow, ADRs
- [docs/DATABASE.md](docs/DATABASE.md) — schema and query patterns
- [docs/DEVELOPMENT_PLAN.md](docs/DEVELOPMENT_PLAN.md) — roadmap, setup, phase notes
- [docs/SECURITY.md](docs/SECURITY.md) — threat model and secret handling
- [docs/PHASE-0-AUDIT.md](docs/PHASE-0-AUDIT.md) — environment audit and risks
- [docs/PHASE-1-IMPLEMENTATION.md](docs/PHASE-1-IMPLEMENTATION.md) — Phase 1 build record and gate results

## License

Not yet chosen. Add a `LICENSE` file before publishing.
