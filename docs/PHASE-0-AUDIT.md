# Phase 0 — Workspace Audit Report

**Date:** 9 November 2026
**Machine:** Windows 11 Pro, 8 GB class laptop
**Scope:** Read-only inspection of the environment plus isolated, disposable verification in `%TEMP%`.
**Nothing outside `repo-atlas/` was modified.**

---

## 1. Workspace inspection

**Working folder:** `C:\Users\panta\OneDrive\Documents\Default Project`

The project lives inside a general-purpose documents folder that contains unrelated work. The
following sibling projects were **observed and left untouched**:

```
backend-development-fundamentals-lab/   backend-labs/        backups/
bdf-labs/                               bdf-labs-manish/     bdf-labs-mokshith/
bdf-varun/                              birthday-experiencegift/
memories-website/                       second-brain-ai/
```

There are also loose files at the workspace root (`app.py`, `agent.py`, `rag_scorer.py`,
`.env`, `.secondbrain-index.db`, …) belonging to the `second-brain` experiment. They are **not**
related to RepoAtlas and were not read beyond the directory listing.

**Target directory:** `repo-atlas/` — existed but was **completely empty (0 entries)**.
No files were overwritten; every file created in this phase is new.

> **Risk flagged:** the workspace sits inside a **OneDrive-synced** folder. `node_modules/` and
> `.venv/` contain tens of thousands of files. See §5, risk R1.

---

## 2. Installed toolchain (verified)

| Tool | Version | Notes |
| --- | --- | --- |
| Windows | 11 Pro, build 10.0.26300 | 64-bit |
| Node.js | **v22.19.0** | `C:\Program Files\nodejs\node.exe` |
| npm | **10.9.3** | Registry: `https://registry.npmjs.org/` |
| Git | **2.55.0.windows.3** | `user.name` and `user.email` configured |
| Python launcher `py` | Present | `C:\Windows\py.exe` |
| Python (default) | **3.14.0** | `%LOCALAPPDATA%\Programs\Python\Python314` |
| Python (secondary) | 3.13.x | Windows Store distribution |
| pip | **26.2.1** | Only reachable as `py -m pip` |

### Environment gaps found

1. **`python` is not on `PATH`.** Invoking `python` fails. Use `py` or `py -3.14`.
2. **`pip` is not on `PATH`.** Use `py -m pip`, or activate a virtual environment first.
3. A second Python (3.13, Windows Store) exists. Two interpreters means version drift is a real
   possibility; the project must pin its interpreter (`py -3.14 -m venv`).
4. Git has **no `core.autocrlf` and no `core.longpaths` set**. RepoAtlas writes a `.gitattributes`
   to normalize line endings, and long paths are a documented risk (R6).

---

## 3. Hardware and capacity

| Resource | Value at audit time |
| --- | --- |
| Total RAM | **7.73 GB** |
| Free RAM | **0.67 GB** (browser + editors open) |
| Free disk on `C:` | **263.3 GB** |

This is the binding constraint. A Next.js dev server, a Uvicorn process, a browser and an editor
must fit in ~8 GB. See risk R2.

---

## 4. Dependency feasibility — verified, not assumed

The highest-risk assumption in this stack is that **Tree-sitter compiles/runs on Python 3.14 on
Windows**, and that the rest of the Python stack has binary wheels (no C/C++ toolchain on this
machine was assumed).

### 4.1 Wheel availability (PyPI metadata, checked live)

| Package | Latest | Windows/3.14 status |
| --- | --- | --- |
| `tree-sitter` | 0.26.1 | ✅ `cp314-cp314-win_amd64.whl` exists |
| `tree-sitter-language-pack` | 1.25.0 | ✅ `cp311-abi3-win_amd64.whl` (forward-compatible with 3.14) |
| `tree-sitter-javascript` | 0.25.0 | ✅ `cp310-abi3-win_amd64.whl` |
| `tree-sitter-typescript` | 0.23.2 | ✅ `cp39-abi3-win_amd64.whl` |
| `tree-sitter-python` | 0.25.0 | ✅ `cp310-abi3-win_amd64.whl` |
| `pydantic-core` | 2.50.4 | ✅ `cp314-cp314-win_amd64.whl` |
| `networkx` | 3.7 | ✅ pure Python (`!=3.14.1` caveat noted) |

### 4.2 Full resolution test

A throwaway virtual environment in `%TEMP%` was created and the backend set was resolved with
`--only-binary=:all:` (i.e. **compilation is forbidden**). It succeeded:

```
Would install ... fastapi-0.162.2 pydantic-2.14.3 pydantic_core-2.50.4
  starlette-1.10.0 uvicorn-0.54.0 tree-sitter-0.26.1
  tree-sitter-language-pack-1.25.0 networkx-3.7 pytest-9.2.0 httpx-0.28.1
```

No source builds, no compiler requirement.

### 4.3 Runtime smoke test

Tree-sitter was then actually installed into that temp venv and used to parse one snippet per
language:

```
python      root=module    children=1  has_error=False
typescript  root=program   children=2  has_error=False
javascript  root=program   children=2  has_error=False
OK
```

**Conclusion:** syntax-aware parsing for JS/TS/Python is feasible on this exact machine, right now,
with zero native build steps. This was the main technical unknown and it is now retired.

The temp environment was **deleted** after the test. Nothing was installed into the project.

### 4.4 Frontend package versions (registry check)

| Package | Latest | Decision |
| --- | --- | --- |
| `next` | 16.4.5 | Use. Requires Node ≥ 20.9 → Node 22.19 ✅ |
| `react` / `react-dom` | 19.3.1 | Use |
| `tailwindcss` | 4.3.5 | Use with `@tailwindcss/postcss` 4.3.5 |
| `@xyflow/react` | 12.12.1 | Use (peer: React ≥ 17 ✅) |
| `vitest` | 5.1.0 | Use |
| `typescript` | 7.0.2 (latest) | **Pin 5.9.3** — see R5 |

---

## 5. Risks and limitations

| ID | Risk | Impact | Mitigation |
| --- | --- | --- | --- |
| **R1** | Project is inside a OneDrive-synced folder | OneDrive will upload `node_modules`/`.venv` (100k+ files), causing CPU/disk churn, sync conflicts and corrupted SQLite WAL files | **Recommended:** keep the repo outside OneDrive (e.g. `C:\dev\repo-atlas`). If it must stay, pause OneDrive sync for this folder and never sync `data/` |
| **R2** | 7.73 GB RAM, **0.67 GB free** at audit | Next dev + Uvicorn + browser will swap; indexing large repos can OOM | Run one dev server at a time when possible; stream/cap parsing; hard file-size and file-count limits; close heavy apps during indexing |
| **R3** | Python 3.14 is young; some tooling lags | Occasional missing wheels for edge dependencies | Verified core stack; pin versions; fallback path documented (Python 3.13) |
| **R4** | `tree-sitter-language-pack` is a third-party bundle whose API/pins can change | Upgrades could break parsing | Wrap it behind our own `LanguageParser` adapter; pin exact versions; keep individual grammar packages as fallback |
| **R5** | TypeScript 7 (native port) is brand new, ecosystem still catching up | Type-check/plugin breakage | Pin `typescript@5.9.3`; revisit after Phase 3 |
| **R6** | Windows path length (260 chars) and case-insensitive paths | Deep `node_modules`-style trees, duplicate detection | Enable `git config --global core.longpaths true`; store repo-relative POSIX paths; normalize case when comparing |
| **R7** | Static import resolution is inherently incomplete (aliases, barrel files, dynamic imports, `__import__`, monkeypatching) | Graph will contain false/missing edges | Explicit confidence model; UI labels estimates; never claim completeness |
| **R8** | Two Python interpreters installed (3.14 + 3.13) | Wrong interpreter used silently | Pin with `py -3.14`; document in README; `requires-python = ">=3.12,<3.15"` |
| **R9** | Secret detection is heuristic | A secret could be indexed and shown | Deny-list by filename **and** content patterns; redact in UI; never send secret-shaped text to AI |
| **R10** | No vector database | "Semantic" search is weaker than embedding search | MVP uses SQLite FTS5 + symbol index; document the limitation; embeddings deferred |
| **R11** | Indexing large repos (>50k files) is slow on this hardware | Poor first-run experience | Ignore lists, size caps, progress reporting, cancellable runs, incremental re-index |
| **R12** | AI answers can hallucinate | Erodes trust | Answers must cite file+line; UI shows snippets; "not found in index" is a valid answer |

---

## 6. Explicit non-goals for the MVP

- Multi-user accounts, teams, or cloud sync
- Remote repository cloning from GitHub/GitLab
- Embedding/vector search
- Language support beyond JS, TS, Python
- Any always-on infrastructure (Docker, Redis, Postgres, queue workers)
- Write access to the analysed repository (RepoAtlas is strictly read-only over target repos)

---

## 7. Verification log

| Check | Method | Result |
| --- | --- | --- |
| Target folder empty | directory listing | 0 entries |
| Sibling projects unaffected | compare listing before/after | unchanged (read-only) |
| Python venv usable | created + ran temp venv | works |
| Backend deps resolvable without a compiler | `pip install --dry-run --only-binary=:all:` | ✅ |
| Tree-sitter actually parses JS/TS/Python | runtime parse smoke test | ✅ |
| Node satisfies Next 16 | `npm view next@16.4.5 engines` → `node >= 20.9.0` | ✅ 22.19.0 |
| npm registry reachable | `npm view <pkg>` | ✅ |
