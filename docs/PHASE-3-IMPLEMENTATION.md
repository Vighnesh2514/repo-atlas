# Phase 3 — Implementation Record

**Date:** 10 November 2026
**Result:** complete — Python, JavaScript and TypeScript are parsed into symbols, imports and
resolved dependencies; results persist in SQLite and drive the explorer UI.
**Supersedes:** none. Phase 0–2 decisions are preserved except where noted in §9.

---

## 1. What was built

### Parser engine (`apps/api/app/parsers/`)

| File | Purpose |
| --- | --- |
| `base.py` | Immutable result dataclasses, `SourceAdapter` protocol, 1-based source-location helpers |
| `registry.py` | Language → adapter registry |
| `tree_sitter_cache.py` | Thread-local `Parser` cache (Tree-sitter parsers are not thread-safe) |
| `python_adapter.py` | Python classes, functions, methods, nested functions, variables, imports |
| `javascript_adapter.py` | ECMAScript walker: functions, classes, methods, variables, imports, re-exports |
| `typescript_adapter.py` | Adds interfaces, type aliases, enums, namespaces, access modifiers, type-only imports |
| `engine.py` | Exception-isolating entry point (`parse_source`) |

### Analysis (`apps/api/app/analysis/`)

| File | Purpose |
| --- | --- |
| `resolver.py` | Static import resolution with explicit statuses and preference tiers |
| `tsconfig.py` | Tolerant JSONC reader for `baseUrl`/`paths` (comments, trailing commas) |

### Indexing & API

| File | Purpose |
| --- | --- |
| `indexer/intelligence.py` | Streaming parse phase, 200-file pages, per-file savepoints, progress counters |
| `services/intelligence.py` | Symbol/import/dependency/statistics read models |
| `api/v1/intelligence.py` | Symbol, import, dependency and statistics endpoints |
| `db/migrations/0003_code_intelligence.sql` | Additive schema for Phase 3 |

### Frontend

| File | Purpose |
| --- | --- |
| `lib/api/intelligence.ts` | Typed, validated intelligence client |
| `components/explorer/symbol-outline.tsx` | File outline, nested symbols, repo-wide symbol search, parse status |
| `components/explorer/explorer-view.tsx` | Files/Symbols tabs, symbol-to-line navigation |
| `components/code/code-viewer.tsx` | Parse badge, symbol range highlight, scroll-to-line |
| Updated dashboard/repository cards | Symbol, import and parse progress |

---

## 2. Database changes (migration 0003)

Additive only; the Phase 1/2 upgrade test now asserts versions 1–3 and data preservation.

- **`symbols`** + `visibility`, `parameters_json`, `language`.
- **`edges`** + `status` (`resolved | unresolved | external | ambiguous`), `import_type`,
  `imported_name`, `alias`, `is_type_only`.
- **`files`** + `symbol_count`, `import_count`, `parse_duration_ms`.
- **`repos`** + `symbol_count`, `import_count`, `dependency_count`.
- **`index_runs`** + `files_parsed`, `files_parse_failed`, `symbols_extracted`,
  `imports_extracted`, `dependencies_resolved`.
- Indexes: `idx_symbols_kind`, `idx_edges_status`, `idx_edges_imported`.

Import declarations live in `edges` (one row per imported symbol) rather than a parallel table, so
the Phase 4 graph and Phase 5 impact analysis use the same source of truth.

---

## 3. Parser architecture

```
bytes ──▶ adapter.parse ──▶ ParseResult { symbols, imports, has_syntax_errors, error }
                                 │
                                 ├─ ParsedSymbol: name, qualname, kind, span, signature,
                                 │                visibility, params, doc, parent index
                                 └─ ParsedImport: module, imported name, alias, type,
                                                  type-only, location
```

- Adapters only read the AST; they never touch the database or FastAPI.
- Tree-sitter points are converted from 0-based rows/byte columns to **1-based lines and character
  columns** with a bisect over precomputed line starts.
- Parser objects are cached **per thread**; scan workers are separate threads.
- Syntax errors set `has_syntax_errors`, but extraction continues from valid regions.
- Empty files produce empty results. Unsupported languages return an explicit error and are never
  stored as parsed source.

### Symbol kinds

`class`, `function`, `method`, `variable`, `interface`, `type_alias`, `enum`, `module`.

### What each language yields

**Python**
- Classes, functions, methods, nested functions/classes, module- and class-level variables.
- Decorated definitions (decorators are not separate symbols; the span starts at `def`/`class`).
- Parameters including `*args`/`**kwargs`; docstrings.
- `import`, `import … as`, `from … import` (single, multiple, aliases, `*`, relative).
- Visibility from naming convention (`__x` private, `_x` protected, dunder/w public).
- Python has no export syntax; `is_exported` stays false and visibility carries intent.

**JavaScript**
- Function declarations, arrow/function expressions bound to variables, classes, methods,
  class fields, top-level variables, nested functions.
- Default, named, namespace and side-effect imports; local export lists and re-exports.
- `#private` methods/fields marked private; `static`/`get`/`set`/`async` visible in the signature.

**TypeScript / TSX**
- Everything above plus interfaces (with method/property signatures), type aliases, enums,
  namespaces, abstract classes/methods, access modifiers.
- Type-only imports (`import type`, inline `type` specifiers) and type-only re-exports.
- TSX components are parsed with the TSX grammar.

---

## 4. Import resolution

Statuses are explicit: `resolved`, `unresolved`, `external`, `ambiguous`. Every edge stores
confidence, method and a human-readable reason.

**ECMAScript**
- Relative paths with extension probing (`.ts .tsx .js .jsx .mjs .cjs .mts .cts`) and `index.*`.
- `./x.js` prefers `x.ts`/`x.tsx` (TypeScript ESM convention) → estimated.
- `index` files are resolved but marked **estimated**.
- Nearest `tsconfig.json`/`jsconfig.json` is discovered by walking up from the importer; JSONC
  comments/trailing commas are supported; `baseUrl` and `paths` aliases resolve → estimated.
- Bare specifiers are `external`; unconfigured `@/`/`~/` aliases are `unresolved`; `node:` is external.
- Multiple candidate files → `ambiguous`, never a guessed target.

**Python**
- Relative imports use the importer's package path (dots → parent traversal).
- Absolute modules resolve against discovered source roots: repository root, `src/`, directories with
  Python project markers, and parents of top-level packages (this makes `apps/api/app/...` work in a
  monorepo).
- `from pkg import name` prefers `pkg/name.py`, then `pkg.py`, then `pkg/__init__.py`.
- Standard library is external; unknown top-level names are external packages; a known local top-level
  package that fails to resolve is `unresolved`.
- Multiple roots matching the same module → `ambiguous`.

Resolution never reads the filesystem outside the repository: candidates are repository-relative and
`../` escapes are rejected before a lookup.

---

## 5. Indexing pipeline

1. The structural scan stores files/directories (Phase 2) and deletes the previous snapshot. Deleting
   files cascades symbols and edges.
2. `run_intelligence` streams supported files in **200-row keyset pages** (no full repository in memory).
3. Each file is read with the 1 MiB cap, parsed, and persisted under a **SAVEPOINT**; any failure rolls
   back only that file and marks it `failed`.
4. Symbols are inserted parent-first; `parent_symbol_id` comes from the parsed parent index.
5. Imports become edges with status/confidence/method/reason.
6. Progress counters are committed per page and surfaced through the run endpoint.
7. Repository totals and run counters are finalised; a failure keeps the run `failed` and the repo
   `error`, and the next scan rebuilds from scratch.

Per-file caps: 5,000 symbols and 2,000 import declarations. Files above the read cap are recorded by
the scanner as `too_large` and are not parsed.

---

## 6. API (all under `/api/v1`)

| Method | Path | Notes |
| --- | --- | --- |
| POST | `/repos/{id}/index` | Canonical full index trigger (202). `/scan` remains a hidden alias |
| GET | `/repos/{id}/index` | Latest run with structure + parse counters (`/scan` alias) |
| GET | `/repos/{id}/symbols` | `path`, `q`, `kind`, `limit`; returns file parse metadata when `path` is set |
| GET | `/repos/{id}/imports` | Imports/re-exports declared by a file |
| GET | `/repos/{id}/dependencies` | `direction=outbound\|inbound\|both`, summary by status |
| GET | `/repos/{id}/intelligence` | Aggregate statistics, parse errors, latest run |

Existing repository/file responses gained `symbol_count`, `import_count`, `dependency_count` and
per-file parse fields. Path validation and error envelopes are unchanged.

---

## 7. Verified results

### Automated

| Check | Result |
| --- | --- |
| Backend tests | ✅ **137 passed** (0 skipped) |
| Frontend tests | ✅ **37 passed** (9 files) |
| Lint / type-check | ✅ clean |
| Production build | ✅ 9 routes |

Coverage includes real fixtures for Python/JS/TS/TSX, empty and malformed files, unsupported
languages, nested symbols, parameters, source locations, type-only imports, re-exports, resolution
statuses, tsconfig aliases, stdlib/third-party classification, ambiguity, persistence, re-indexing,
deletion cascade, per-file failure isolation and API validation.

### Real repository (`C:\dev\repo-atlas`)

| Metric | Value |
| --- | --- |
| Files stored | 156 |
| Supported files parsed | 123 |
| Symbols | 1,165 |
| Import declarations | 668 |
| Edges resolved to files | 329 |
| Distinct resolved targets | 71 |
| Partial parses | 1 (the intentionally broken Phase 3 fixture) |
| Full scan + parse | **529 ms** |

Browser verification: symbol tab rendered the 95-symbol outline for `repos.py`, clicking
`create_repository` navigated to `line=131&endLine=136`, six lines were highlighted, the header showed
`PARSED · 95 symbols`, and there were **0 console errors**.

### Memory

Uvicorn (after scanning): **36.7 MB** working set; Next.js production server: **77.9 MB**.
Parsing is streaming; the only repository-wide structures are a path→id map and the tsconfig cache.

---

## 8. Bugs found and fixed during verification

1. **Monorepo Python roots.** Imports like `from app.db.session import get_db` were classified
   external because only the repository root and `src/` were search roots. Source-root discovery now
   includes marker directories and parents of top-level packages; resolved edges on this repository
   rose from 191 to 329.
2. **Index imports mislabeled.** `./components` resolving to `components/index.ts` was marked verified;
   preference tiers now mark index resolution as `estimated` / `index_file`.
3. **Python package vs submodule tie.** `from app.services import users` saw both `services/__init__.py`
   and `services/users.py` as ambiguous; submodules are now preferred.
4. **Nested tsconfig ignored.** Alias resolution only read the repository-root config; it now finds the
   nearest config per importer, with paths relative to that config.
5. **Inbound dependency labelled with the wrong side.** Inbound rows exposed the queried file instead
   of the dependent importer; corrected.

---

## 9. Deviations from the Phase 0 plan

1. **Full rescan, not incremental.** Re-parsing is fast at this scale (≈0.5 s for this repository);
   hash-based incremental parsing remains future work.
2. **Import declarations live in `edges`.** No parallel `imports` table; one row per imported symbol,
   with file-level resolution. This keeps Phase 4/5 on one graph source.
3. **No symbol-to-symbol import resolution.** `imported_name` is stored as text; `dst_symbol_id` stays
   null. Resolving exported names to target symbols is a larger feature and not required for the phase.
4. **tsconfig `extends`/project references/package `exports` maps are not evaluated.** Only `baseUrl`
   and `paths` from the nearest config.
5. **Python variables only at module/class scope; JS/TS variables only outside function scope.**
   Local variables are intentionally omitted to keep outlines readable; nested functions are kept.
6. **Python LSP export flag stays false.** Python has no export statement; visibility is the signal.

---

## 10. Known limitations

- Static analysis only: dynamic imports, `require()` (CommonJS), `import()` expressions, `__import__`,
  monkeypatching, and runtime-computed paths are not extracted as imports.
- Class heritage (`extends`/`implements`) is visible in signatures but not stored as graph edges; that
  belongs to Phase 4.
- JS/TS doc comments are not captured (Python docstrings are).
- Resolution is heuristic: aliases via plugin configs, package `exports`, and unusual source layouts
  may be `unresolved` or `ambiguous`. The API never invents a target.
- TS overload signatures may not each become a symbol; duplicates at the same line are ignored.
- Syntax errors yield partial extraction; symbols inside malformed regions can be missing.
- Parse cap: 1 MiB per file, 5,000 symbols and 2,000 imports per file.
- No indexing cancellation; a restart marks the run failed and the next scan rebuilds.
- Symbol source is preserved by file/line range rather than duplicated in SQLite.
