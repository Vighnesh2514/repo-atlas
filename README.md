# RepoAtlas

**Visual Codebase Intelligence** — a local-first tool for understanding unfamiliar codebases.

RepoAtlas indexes a local repository, extracts its structure, and lets you browse and search it
without uploading anything. Dependency graphs, symbol intelligence and AI answers arrive in later
phases.

> **Status: Phase 2 — Repository Explorer complete.** You can register a local repository, scan it,
> browse the folder tree, search file names and read source with syntax highlighting.
> Graph, symbol intelligence and AI are **not implemented yet** and are labelled as such in the UI.

---

## What works today

| Capability | Status |
| --- | --- |
| Repository Explorer | ✅ Import a local folder, scan structure, browse folders and files |
| File search | ✅ Case-insensitive search by file name or path |
| Source viewer | ✅ Syntax highlighting, line numbers, read-only, 1 MiB read limit |
| Safety | ✅ Excludes secrets, binaries, generated files, build output and symlinks |
| Code Intelligence (AST symbols) | ⏳ Phase 3 |
| Visual Architecture (dependency graph) | ⏳ Phase 4 |
| Impact Analysis | ⏳ Phase 5 |
| AI Assistant | ⏳ Phase 6 |

## Design principles

1. **Local-first.** Indexing and parsing never leave the machine.
2. **Evidence over guesses.** Future graph edges carry a confidence level; estimates are labelled.
3. **Boring infrastructure.** SQLite, the local filesystem, and one Python process. No Docker, Redis, Postgres or vector database.
4. **Consent before egress.** Source code is only sent to an AI provider when you explicitly configure and enable one.

## Stack

**Frontend** — Next.js 16.4.5 (App Router, Turbopack), React 19.3.1, TypeScript 5.9.3,
Tailwind CSS 4.3.5, `prism-react-renderer` 2.4.1, React Flow (`@xyflow/react` 12.12.1, reserved for
Phase 4), Vitest 5.1.0
**Backend** — Python 3.14, FastAPI 0.162.2, Pydantic 2.14.3, Uvicorn 0.54.0, SQLite 3.50.4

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
| `REPO_ATLAS_MAX_FILE_BYTES` | `apps/api/.env` | `1048576` | Largest file the viewer will read |
| `REPO_ATLAS_MAX_FILES` | `apps/api/.env` | `50000` | Files stored per repository |
| `REPO_ATLAS_MAX_DEPTH` | `apps/api/.env` | `32` | Directory recursion depth |
| `REPO_ATLAS_EXCLUDE_DIRS` | `apps/api/.env` | — | Extra folder names to exclude |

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

Open <http://127.0.0.1:3000>, go to **Repositories**, paste an absolute folder path (or use
**Browse**), then **Import repository**. The scan starts automatically; open the repository to
explore it.

API docs: <http://127.0.0.1:8000/api/docs>

## API

All endpoints are under `/api/v1`. Errors use one envelope:
`{"error": {"code", "message", "details?"}}`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness + public service identity |
| POST | `/repos` | Register a local repository (`{"path": "C:\\..."}`) |
| GET | `/repos` | List registered repositories |
| GET | `/repos/{id}` | Repository details and counts |
| DELETE | `/repos/{id}` | Remove from RepoAtlas (never touches disk) |
| POST | `/repos/{id}/scan` | Start a background scan (202) |
| GET | `/repos/{id}/scan` | Latest scan run and progress |
| GET | `/repos/{id}/tree?path=` | One directory level |
| GET | `/repos/{id}/file?path=` | Read a source file (size/binary/secret checks) |
| GET | `/repos/{id}/search?q=` | File-name/path search |
| GET | `/fs/roots` | Local drives + home (folder picker) |
| GET | `/fs/directories?path=` | List subfolders only (folder picker) |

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
│  │  ├─ components/       # layout, dashboard, repositories, explorer, code, system, ui
│  │  ├─ lib/              # api clients, hooks, formatting, navigation
│  │  ├─ styles/           # Tailwind v4 theme + globals
│  │  └─ tests/            # Vitest + Testing Library
│  └─ api/                 # FastAPI backend
│     ├─ app/{api,core,db,indexer,services,parsers,analysis,ai}/
│     └─ tests/
├─ data/                   # Local SQLite database + caches (git-ignored)
├─ docs/                   # PRD, architecture, database, plan, security, phase records
└─ scripts/                # dev.ps1
```

## Documentation

- [docs/PRD.md](docs/PRD.md) — requirements, scope, acceptance criteria
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — components, data flow, ADRs
- [docs/DATABASE.md](docs/DATABASE.md) — schema and query patterns
- [docs/DEVELOPMENT_PLAN.md](docs/DEVELOPMENT_PLAN.md) — roadmap, setup, phase notes
- [docs/SECURITY.md](docs/SECURITY.md) — threat model and secret handling
- [docs/PHASE-0-AUDIT.md](docs/PHASE-0-AUDIT.md) — environment audit and risks
- [docs/PHASE-1-IMPLEMENTATION.md](docs/PHASE-1-IMPLEMENTATION.md) — Phase 1 build record
- [docs/PHASE-2-IMPLEMENTATION.md](docs/PHASE-2-IMPLEMENTATION.md) — Phase 2 build record

## License

Not yet chosen. Add a `LICENSE` file before publishing.
