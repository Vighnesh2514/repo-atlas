# Phase 1 — Implementation Record

**Date:** 9 November 2026
**Result:** complete — both services run, communicate, and all gates pass.
**Supersedes:** none. Phase 0 decisions are preserved except where noted in §4.

---

## 1. What was built

### Backend (`apps/api`)

| Area | Files |
| --- | --- |
| App factory + lifespan | `app/main.py` |
| Settings (env-driven, frozen) | `app/core/config.py` |
| Structured logging (JSON/text) | `app/core/logging.py` |
| Error type + envelopes | `app/core/errors.py`, `app/api/error_handlers.py` |
| Request id, access log, security headers | `app/core/middleware.py` |
| Versioned router | `app/api/router.py`, `app/api/v1/health.py` |
| SQLite connection + migrations | `app/db/connection.py`, `app/db/migrations/0001_init.sql` |
| Dependencies | `requirements.txt`, `requirements-dev.txt`, `pytest.ini` |
| Tests (24) | `tests/conftest.py`, `test_health.py`, `test_startup.py`, `test_errors.py`, `test_config.py` |
| Env example | `.env.example` |

`GET /api/v1/health` returns exactly:

```json
{"status": "ok", "service": "repo-atlas-api", "version": "0.1.0"}
```

At startup the app creates the data directory, opens SQLite with the Phase 0 pragmas
(WAL, foreign keys, `synchronous=NORMAL`), and applies pending migrations. The full Phase 0 schema
is created now, so later phases only add data.

### Frontend (`apps/web`)

| Area | Files |
| --- | --- |
| App Router shell | `app/layout.tsx`, `app/page.tsx`, five placeholder routes |
| Sidebar / top bar / shell | `components/layout/{sidebar,topbar,app-shell}.tsx` |
| Dashboard sections | `components/dashboard/{stat-card,import-placeholder,recent-repositories,roadmap-panel,atlas-illustration}.tsx` |
| Connection status (shared request) | `components/system/api-status.tsx`, `lib/hooks/use-api-health.ts` |
| UI primitives | `components/ui/{button,badge,panel,skeleton,empty-state,page-header,placeholder-page,icons}.tsx` |
| API client + validation | `lib/api/{client,health}.ts`, `lib/navigation.ts`, `lib/utils/cn.ts` |
| Theme | `styles/globals.css` (Tailwind v4 `@theme` tokens) |
| Config | `next.config.ts`, `tsconfig.json`, `eslint.config.mjs`, `vitest.config.mts`, `vitest.setup.ts`, `.env.example` |
| Tests (14) | `tests/{dashboard,api-status,health,sidebar}.test.*` |

The browser only calls same-origin `/api/*`. `next.config.ts` is the **single** place that knows the
backend origin (`BACKEND_API_URL`, default `http://127.0.0.1:8000`).

---

## 2. Gate results (measured, not assumed)

| # | Gate | Command | Result |
| --- | --- | --- | --- |
| 1 | Backend starts | `python -m uvicorn app.main:app --app-dir apps/api --host 127.0.0.1 --port 8000` | ✅ `Application startup complete.` |
| 2 | Health contract | `GET /api/v1/health` | ✅ `{"status":"ok","service":"repo-atlas-api","version":"0.1.0"}` |
| 3 | DB created + migrated | startup | ✅ `data/atlas.db`, `schema_migrations` version 1 |
| 4 | Backend tests | `python -m pytest` | ✅ **24 passed** in 0.40 s |
| 5 | Python compiles | `python -m compileall -q apps/api/app apps/api/tests` | ✅ exit 0 |
| 6 | Frontend tests | `npm test` | ✅ **14 passed** (4 files) in 4.59 s |
| 7 | Lint | `npm run lint` | ✅ clean, 0 problems |
| 8 | Type-check | `npm run typecheck` | ✅ clean |
| 9 | Production build | `npm run build` | ✅ compiled in 6.2 s, TS in 5.4 s, 9 static routes |
| 10 | Frontend starts | `next start -H 127.0.0.1 -p 3000` | ✅ ready in ~260 ms |
| 11 | Proxy works | `GET http://127.0.0.1:3000/api/v1/health` | ✅ same payload through Next |
| 12 | Dashboard renders | `GET http://127.0.0.1:3000/` | ✅ HTTP 200, contains "RepoAtlas" + "Dashboard" |
| 13 | Loopback only | request to LAN IP `172.20.10.9:3000` | ✅ connection blocked |

---

## 3. Memory observations (production servers)

Measured with `WorkingSet64` / `PrivateMemorySize64` after one warm request:

| Process | Working set | Private |
| --- | --- | --- |
| Uvicorn (real process) | **54.9 MB** | — |
| venv launcher shim | 4.0 MB | 0.8 MB |
| Next.js production server | **71.5 MB** | 83.7 MB |

Both services together sit around **130–160 MB**, which is comfortable on an 8 GB machine.
`npm run build` used 10 worker processes for static generation (Next default) and peaked above the
runtime footprint; build and dev server should not be run simultaneously on this machine.

No background daemons, no Docker, no database server.

---

## 4. Deviations from the Phase 0 plan (and why)

1. **Health path is `/api/v1/health`**, not `/api/health`. The Phase 1 brief specifies a versioned
   API; all future endpoints follow the same prefix. `ARCHITECTURE.md` §3 was updated.
2. **Turbopack kept instead of webpack.** Next 16.4.5 ships Turbopack as the default and its official
   scaffold integrates Tailwind through `@tailwindcss/turbopack` (no `postcss.config` file). Phase 0
   suggested webpack to save memory; that was speculative. The measured production footprint is low,
   so the canonical setup is retained. If dev memory becomes a problem, revisit with measurements.
3. **`httpx2==2.16.0` instead of `httpx`.** Starlette 1.10's `TestClient` prefers `httpx2` and emits
   a deprecation warning for `httpx`. Switching removed the warning; no production impact.
4. **`jsdom` pinned to 29.1.1, declared at the workspace root.** jsdom 30/31 require Node
   `^22.22.2` and this machine has 22.19.0. Without the root pin, npm auto-installed jsdom 31 as
   Vitest's optional peer, producing an `EBADENGINE` warning. 29.1.1 supports Node `^22.13.0`.
5. **Next binds explicitly to `127.0.0.1`.** `next dev`/`next start` default to all interfaces and
   printed a LAN URL during verification. Both scripts now pass `--hostname 127.0.0.1`, and the gate
   test confirms the LAN address is unreachable.
6. **`python-dotenv==1.2.4` pinned explicitly.** It was already a transitive dependency of
   `uvicorn[standard]`; the direct pin makes `.env` loading an intentional contract.
7. **Schema created in Phase 1.** Phase 0's plan listed migrations under Phase 1 already; the full
   `0001_init.sql` is applied so Phase 2 starts with a ready database.

---

## 5. Notes and known limitations

- `eslint@9.39.5` prints a deprecation notice during `npm install` (ESLint 10 exists). The official
  Next 16 template pins `^9` and `eslint-config-next` accepts `>=9`; staying on 9 is deliberate until
  the Next template moves.
- Health is a liveness/identity check only. It intentionally does **not** query SQLite, so the
  response contract stays exactly three fields. A separate readiness endpoint can be added later.
- Placeholder routes state "Not available yet" and never imply working functionality.
- The dashboard shows `0` repositories and `—` for metrics that cannot exist before indexing.
- No authentication: the app is a single-user localhost tool and binds to loopback only.
