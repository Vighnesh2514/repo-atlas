# RepoAtlas — Database Design

**Engine:** SQLite (verified on this machine: **3.50.4**, FTS5 ✅, recursive CTEs ✅)
**File:** `data/atlas.db` (git-ignored) + `data/atlas.db-wal`, `-shm`
**Access layer:** plain `sqlite3` with hand-written SQL and numbered migration files. **No ORM.**

---

## 1. Why this shape

Three questions drive the schema:

1. *What is in this repository?* → `files`, `symbols`
2. *What depends on what?* → `edges` (the single source of truth for the graph)
3. *What text do I need to answer a question?* → `code_chunks` + FTS5

Everything else (`repos`, `index_runs`, `settings`, chat) is bookkeeping around those three.

**NetworkX is not stored.** The graph is rebuilt from `edges` on demand. One source of truth means
the database and the visualization can never disagree (ADR-5).

---

## 2. Connection settings

Applied once per connection:

```sql
PRAGMA journal_mode = WAL;        -- concurrent reads while indexing writes
PRAGMA foreign_keys = ON;         -- SQLite defaults to OFF; must be per-connection
PRAGMA synchronous = NORMAL;      -- safe with WAL, much faster
PRAGMA busy_timeout = 5000;
PRAGMA temp_store = MEMORY;
PRAGMA cache_size = -20000;       -- ~20 MB, appropriate for 8 GB RAM
```

Write policy: scans never mutate the published index in place. Each scan builds its changed rows in
a per-scan staging database and publishes them in one `BEGIN IMMEDIATE` transaction (section 6).
One writer at a time per repository (`threading.Lock`). Request reads use short-lived connections;
GET/HEAD requests and the local-only POST read routes hold one deferred read transaction so every
query observes a single published generation.

---

## 3. Schema (migration `0001_init.sql`)

### 3.1 Bookkeeping

```sql
CREATE TABLE schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    applied_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE repos (
    id                INTEGER PRIMARY KEY,
    name              TEXT    NOT NULL,
    root_path         TEXT    NOT NULL UNIQUE,      -- normalized absolute path
    is_git            INTEGER NOT NULL DEFAULT 0,
    git_branch        TEXT,
    default_ignore    INTEGER NOT NULL DEFAULT 1,
    index_generation  INTEGER NOT NULL DEFAULT 0,   -- bumped on every successful run
    status            TEXT    NOT NULL DEFAULT 'new'
                      CHECK (status IN ('new','indexing','ready','error')),
    last_indexed_at   TEXT,
    created_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
```

### 3.2 Files

```sql
CREATE TABLE files (
    id            INTEGER PRIMARY KEY,
    repo_id       INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    rel_path      TEXT    NOT NULL,                  -- always POSIX-style, repo-relative
    dir_path      TEXT    NOT NULL DEFAULT '',       -- parent, '' for root
    name          TEXT    NOT NULL,
    ext           TEXT    NOT NULL DEFAULT '',
    language      TEXT,                              -- 'javascript' | 'typescript' | 'tsx' | 'python' | NULL
    size_bytes    INTEGER NOT NULL DEFAULT 0,
    mtime_ns      INTEGER NOT NULL DEFAULT 0,
    content_hash  TEXT,                              -- full-file sha256 of raw bytes; NULL when unreadable or awaiting parse
    line_count    INTEGER NOT NULL DEFAULT 0,
    parse_status  TEXT    NOT NULL DEFAULT 'pending'
                  CHECK (parse_status IN ('pending','ok','partial','failed','skipped')),
    parse_error   TEXT,
    is_binary     INTEGER NOT NULL DEFAULT 0,
    is_generated  INTEGER NOT NULL DEFAULT 0,
    indexed_at    TEXT,
    index_run_id  INTEGER REFERENCES index_runs(id) ON DELETE SET NULL,
    UNIQUE (repo_id, rel_path)
);

CREATE INDEX idx_files_dir        ON files (repo_id, dir_path);
CREATE INDEX idx_files_language   ON files (repo_id, language);
CREATE INDEX idx_files_hash       ON files (repo_id, content_hash);
CREATE INDEX idx_files_status     ON files (repo_id, parse_status);
```

`rel_path` is stored POSIX-style (`src/lib/a.ts`) regardless of OS. Windows separators are converted
at the filesystem boundary only. This keeps equality checks, URL routes and graph identifiers stable.

### 3.3 Symbols

```sql
CREATE TABLE symbols (
    id            INTEGER PRIMARY KEY,
    repo_id       INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    file_id       INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    parent_symbol_id INTEGER REFERENCES symbols(id) ON DELETE CASCADE,
    name          TEXT    NOT NULL,
    qualname      TEXT    NOT NULL,                  -- 'Class.method'
    kind          TEXT    NOT NULL
                  CHECK (kind IN ('function','method','class','interface','type_alias',
                                  'enum','variable','module','decorator')),
    start_line    INTEGER NOT NULL,
    start_col     INTEGER NOT NULL,
    end_line      INTEGER NOT NULL,
    end_col       INTEGER NOT NULL,
    signature     TEXT,                              -- first line(s), truncated
    is_exported   INTEGER NOT NULL DEFAULT 0,
    doc           TEXT,                              -- docstring / leading comment, truncated
    UNIQUE (file_id, qualname, start_line)
);

CREATE INDEX idx_symbols_file   ON symbols (file_id, start_line);
CREATE INDEX idx_symbols_name   ON symbols (repo_id, name);
CREATE INDEX idx_symbols_qual   ON symbols (repo_id, qualname);
```

Line/column values are **1-based** and column values are **UTF-8 byte offsets converted to character
offsets** at extraction time, so the UI can map them onto rendered text.

### 3.4 Edges — the graph

```sql
CREATE TABLE edges (
    id              INTEGER PRIMARY KEY,
    repo_id         INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    src_file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    src_symbol_id   INTEGER REFERENCES symbols(id) ON DELETE CASCADE,
    dst_file_id     INTEGER REFERENCES files(id) ON DELETE CASCADE,   -- NULL when unresolved/external
    dst_symbol_id   INTEGER REFERENCES symbols(id) ON DELETE CASCADE,

    kind            TEXT    NOT NULL
                    CHECK (kind IN ('imports','re_exports','imports_symbol','extends',
                                    'implements','calls','references')),
    target_specifier TEXT   NOT NULL,        -- raw text: '../lib/x', 'react', 'pkg.mod'
    target_kind     TEXT    NOT NULL DEFAULT 'file'
                    CHECK (target_kind IN ('file','package','unresolved')),

    confidence      TEXT    NOT NULL
                    CHECK (confidence IN ('verified','estimated')),
    resolution      TEXT    NOT NULL
                    CHECK (resolution IN ('relative','tsconfig_paths','baseurl','index_file',
                                          'package_entry','python_module','same_file',
                                          'name_match','dynamic','unknown')),
    reason          TEXT,                    -- human-readable, shown in the UI

    line            INTEGER NOT NULL,
    col             INTEGER NOT NULL,
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX idx_edges_src    ON edges (repo_id, src_file_id, kind);
CREATE INDEX idx_edges_dst    ON edges (repo_id, dst_file_id, kind);   -- impact analysis
CREATE INDEX idx_edges_target ON edges (repo_id, target_kind);
CREATE INDEX idx_edges_conf   ON edges (repo_id, confidence);
```

**Confidence contract** (enforced by convention in the resolver, asserted in tests):

| `resolution` | Default `confidence` |
| --- | --- |
| `relative`, `same_file` | verified |
| `python_module` (resolves to an indexed file) | verified |
| `tsconfig_paths`, `baseurl`, `index_file`, `package_entry` | estimated (unless followed to a single concrete file) |
| `name_match`, `dynamic` | estimated |
| `unknown` | edge is **not written**; file is marked unresolved instead |

Every `estimated` row must have a non-null `reason`.

### 3.5 Code chunks + FTS5

```sql
CREATE TABLE code_chunks (
    id            INTEGER PRIMARY KEY,
    repo_id       INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    file_id       INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    symbol_id     INTEGER REFERENCES symbols(id) ON DELETE CASCADE,
    start_line    INTEGER NOT NULL,
    end_line      INTEGER NOT NULL,
    text          TEXT    NOT NULL,
    token_estimate INTEGER NOT NULL DEFAULT 0,
    chunk_hash    TEXT    NOT NULL
);

CREATE INDEX idx_chunks_file ON code_chunks (file_id, start_line);
CREATE INDEX idx_chunks_repo ON code_chunks (repo_id);

CREATE VIRTUAL TABLE code_chunks_fts USING fts5(
    text,
    content='code_chunks',
    content_rowid='id',
    tokenize="unicode61 remove_diacritics 2"
);

CREATE TRIGGER chunks_ai AFTER INSERT ON code_chunks BEGIN
    INSERT INTO code_chunks_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER chunks_ad AFTER DELETE ON code_chunks BEGIN
    INSERT INTO code_chunks_fts(code_chunks_fts, rowid, text)
    VALUES ('delete', old.id, old.text);
END;

CREATE TRIGGER chunks_au AFTER UPDATE ON code_chunks BEGIN
    INSERT INTO code_chunks_fts(code_chunks_fts, rowid, text)
    VALUES ('delete', old.id, old.text);
    INSERT INTO code_chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
```

Chunking: one chunk per top-level symbol (functions/classes), plus a file-header chunk for imports
and module-level statements. Chunks are capped at ~120 lines / ~1,500 tokens.
**Secret-shaped content is excluded before insert** (see [SECURITY.md](SECURITY.md)).

### 3.6 Index runs

```sql
CREATE TABLE index_runs (
    id             INTEGER PRIMARY KEY,
    repo_id        INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    status         TEXT    NOT NULL DEFAULT 'queued'
                   CHECK (status IN ('queued','running','completed','failed','cancelled')),
    trigger        TEXT    NOT NULL DEFAULT 'manual'
                   CHECK (trigger IN ('manual','startup','incremental')),
    started_at     TEXT,
    finished_at    TEXT,
    files_seen     INTEGER NOT NULL DEFAULT 0,
    files_indexed  INTEGER NOT NULL DEFAULT 0,
    files_unchanged INTEGER NOT NULL DEFAULT 0,
    files_skipped  INTEGER NOT NULL DEFAULT 0,
    files_failed   INTEGER NOT NULL DEFAULT 0,
    error_message  TEXT
);

CREATE INDEX idx_runs_repo ON index_runs (repo_id, started_at DESC);
```

### 3.7 AI conversations (non-secret)

```sql
CREATE TABLE conversations (
    id         INTEGER PRIMARY KEY,
    repo_id    INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    title      TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE messages (
    id              INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('user','assistant','system')),
    content         TEXT NOT NULL,
    citations_json  TEXT,          -- [{path,start_line,end_line,symbol}]
    provider        TEXT,
    model           TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX idx_messages_conv ON messages (conversation_id, id);
```

### 3.8 Settings (non-secret only)

```sql
CREATE TABLE settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
```

**Never store API keys here.** Keys live in an environment variable or the OS credential store.
Phase 5.3 Stage 1 stores only per-repository consent metadata under
`ai_consent:<repo_id>`: provider, model, configuration fingerprint and consent timestamp. It does not
store the provider base URL, API key, source code, prompts or provider responses. Phase 6 adds **no
schema changes** and no conversation persistence; assistant history is client-held session state.
Phase 7 impact analysis also adds **no schema changes**; it reuses `files`, `symbols`, `edges` and the
generation-keyed in-memory graph cache.

---

## 3.9 Migration 0002 — Repository Explorer (Phase 2)

Additive only; no Phase 1 table is recreated and no row is dropped.

```sql
-- denormalised aggregate counts for the repository list
ALTER TABLE repos ADD COLUMN file_count          INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN directory_count     INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN supported_file_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN total_size_bytes    INTEGER NOT NULL DEFAULT 0;

-- why a stored file cannot be read/parsed: 'unsupported' | 'too_large' | NULL
ALTER TABLE files ADD COLUMN skip_reason TEXT;

-- scan progress and honest skip counters
ALTER TABLE index_runs ADD COLUMN directories_seen   INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN skipped_directories INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN skipped_files      INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN truncated          INTEGER NOT NULL DEFAULT 0;

CREATE TABLE directories (
    id              INTEGER PRIMARY KEY,
    repo_id         INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    rel_path        TEXT    NOT NULL,      -- '' for the repository root
    parent_path     TEXT    NOT NULL,
    name            TEXT    NOT NULL,
    depth           INTEGER NOT NULL DEFAULT 0,
    file_count      INTEGER NOT NULL DEFAULT 0,
    child_dir_count INTEGER NOT NULL DEFAULT 0,
    UNIQUE (repo_id, rel_path)
);

CREATE INDEX idx_dirs_parent ON directories (repo_id, parent_path);
CREATE INDEX idx_files_name  ON files (repo_id, name);
```

**Why a `directories` table:** deriving the tree from `files` cannot represent empty folders and
requires scanning all descendants for a single directory listing. Storing directories explicitly makes
one-level listing O(children) and keeps empty folders visible. `repo.directory_count` excludes the
root; the root row (`rel_path = ''`) exists for internal lookups but is never returned as a child.

---



## 3.10 Migration 0003 — Code Intelligence (Phase 3)

Additive only. Verified by `test_additive_migrations_upgrade_existing_database_in_place`.

```sql
ALTER TABLE symbols ADD COLUMN visibility TEXT;
ALTER TABLE symbols ADD COLUMN parameters_json TEXT;   -- JSON array of parameter names
ALTER TABLE symbols ADD COLUMN language TEXT;

-- Import declaration detail on the existing edge model.
ALTER TABLE edges ADD COLUMN status TEXT NOT NULL DEFAULT 'resolved';
ALTER TABLE edges ADD COLUMN import_type TEXT;          -- named | default | namespace | star | ...
ALTER TABLE edges ADD COLUMN imported_name TEXT;
ALTER TABLE edges ADD COLUMN alias TEXT;
ALTER TABLE edges ADD COLUMN is_type_only INTEGER NOT NULL DEFAULT 0;

ALTER TABLE files ADD COLUMN symbol_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE files ADD COLUMN import_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE files ADD COLUMN parse_duration_ms INTEGER;

ALTER TABLE repos ADD COLUMN symbol_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN import_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN dependency_count INTEGER NOT NULL DEFAULT 0;

ALTER TABLE index_runs ADD COLUMN files_parsed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN files_parse_failed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN symbols_extracted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN imports_extracted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN dependencies_resolved INTEGER NOT NULL DEFAULT 0;

CREATE INDEX idx_symbols_kind   ON symbols (repo_id, kind);
CREATE INDEX idx_edges_status   ON edges   (repo_id, status);
CREATE INDEX idx_edges_imported ON edges   (repo_id, imported_name);
```

**Why imports live in `edges`:** an import declaration is a dependency edge. One row is written per
imported symbol, with `src_file_id` set and `dst_file_id` set only when resolution succeeds. This keeps
the Phase 4 graph and Phase 5 impact analysis on a single source of truth.

## 3.11 Migration 0004 — Function call indexes (Phase 9.6)

Additive indexes only. No table, column or existing row is rewritten. Verified by
`test_additive_migrations_upgrade_existing_database_in_place`.

```sql
CREATE INDEX IF NOT EXISTS idx_edges_src_symbol
    ON edges (repo_id, src_symbol_id)
    WHERE src_symbol_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_edges_dst_symbol
    ON edges (repo_id, dst_symbol_id)
    WHERE dst_symbol_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_edges_call_dst
    ON edges (repo_id, kind, dst_symbol_id)
    WHERE kind = 'calls' AND dst_symbol_id IS NOT NULL;
```

Call edges reuse `edges.kind='calls'` with `src_symbol_id`, `dst_symbol_id`, `target_specifier`,
`line`, `col`, `status`, `confidence`, `resolution` and `reason`. One row represents one call site.
Import/re-export edges and their semantics are unchanged.

**Status vocabulary:** `resolved` (target file known), `unresolved` (declaration known, no target),
`external` (stdlib/third-party/built-in), `ambiguous` (multiple candidate files). `confidence` is
`verified` for direct relative/module matches and `estimated` for index files and tsconfig aliases.

**Symbol identity:** `UNIQUE(file_id, qualname, start_line)` allows same-named symbols in different
scopes and overloads on different lines, while `INSERT OR IGNORE` prevents exact duplicates.

## 3.12 Migration 0005 — Runtime coverage evidence (Phase 9.8)

Additive only; no existing table/row is changed. Verified by
`test_additive_migrations_upgrade_existing_database_in_place`.

```sql
CREATE TABLE coverage_reports (...);   -- report identity, format, revision, generation,
                                       -- active flag, aggregate counts, warnings
CREATE TABLE coverage_files (...);     -- matched/unmatched file summaries + content hash
CREATE TABLE coverage_lines (...);     -- normalized executable line/hit evidence
CREATE TABLE coverage_functions (...); -- function status/line counts/span snapshot
```

Reports are retained by id; one report per repository is active and supplies the default summary.
`coverage_functions.symbol_id` is nullable and `ON DELETE SET NULL`; path/qualname/start_line remain
so a stale report can still be explained after symbols are rebuilt. A report replacement only flips
`is_active`; unrelated reports are never overwritten or deleted.

---

## 4. Key queries

### 4.1 One directory level (tree)

```sql
-- immediate child directories (the root row never lists itself)
SELECT name, rel_path, file_count, child_dir_count
FROM directories
WHERE repo_id = ? AND parent_path = ? AND rel_path <> ''
ORDER BY name COLLATE NOCASE;

-- immediate files
SELECT name, rel_path, size_bytes, ext, language, parse_status, skip_reason
FROM files
WHERE repo_id = ? AND dir_path = ?
ORDER BY name COLLATE NOCASE;
```

### 4.2 File with symbols

```sql
SELECT * FROM symbols WHERE file_id = ? ORDER BY start_line;
```

### 4.3 Direct inbound dependents (impact, depth 1)

```sql
SELECT DISTINCT
       e.src_file_id,
       f.rel_path       AS dependent,
       e.kind,
       e.confidence,
       e.resolution,
       e.reason,
       e.line
FROM edges e
JOIN files f ON f.id = e.src_file_id
WHERE e.repo_id = ?
  AND e.dst_file_id = ?
  AND e.kind IN ('imports','re_exports','imports_symbol')
ORDER BY e.confidence DESC, dependent;
```

### 4.4 Transitive inbound dependents (depth-bounded)

```sql
WITH RECURSIVE impact(file_id, depth, path) AS (
    SELECT ?, 0, ''
    UNION ALL
    SELECT e.src_file_id, i.depth + 1, i.path || ',' || e.src_file_id
    FROM edges e
    JOIN impact i ON e.dst_file_id = i.file_id
    WHERE e.repo_id = ?
      AND i.depth < ?               -- hard cap, e.g. 5
      AND instr(i.path, ',' || e.src_file_id || ',') = 0   -- cycle guard
)
SELECT i.file_id, MIN(i.depth) AS distance,
       f.rel_path,
       MAX(CASE WHEN e.confidence = 'estimated' THEN 1 ELSE 0 END) AS has_estimate
FROM impact i
JOIN files f ON f.id = i.file_id
LEFT JOIN edges e ON e.repo_id = ? AND e.src_file_id = i.file_id
WHERE i.depth > 0
GROUP BY i.file_id
ORDER BY distance, rel_path;
```

The path-based cycle guard avoids revisiting nodes without a separate visited table.
Aggregate UI counts **must** split verified vs estimated.

### 4.5 Full-text code search

```sql
SELECT c.file_id, f.rel_path, c.start_line, c.end_line,
       snippet(code_chunks_fts, 0, '[', ']', '…', 12) AS preview,
       bm25(code_chunks_fts) AS score
FROM code_chunks_fts
JOIN code_chunks c ON c.id = code_chunks_fts.rowid
JOIN files f       ON f.id = c.file_id
WHERE code_chunks_fts MATCH ?
  AND c.repo_id = ?
ORDER BY score
LIMIT 20;
```

Query strings are tokenized to alphanumeric words, each quoted and prefix-matched (`"token"*`), or
joined as a quoted phrase when the user supplies surrounding quotes. Quoting prevents FTS5 keywords
(`AND`, `OR`, `NOT`, `NEAR`) from being interpreted as operators. All values are parameterised.

### 4.6 Graph payload (filtered, compact)

```sql
SELECT id, rel_path, language FROM files WHERE repo_id = ? AND language IS NOT NULL;

SELECT src_file_id, dst_file_id, kind, confidence
FROM edges
WHERE repo_id = ? AND dst_file_id IS NOT NULL
  AND (? IS NULL OR confidence = ?);
```

### 4.7 File-name search (Phase 2)

```sql
-- Input is escaped: \ % _ are prefixed with \ so user text is never a wildcard.
SELECT name, rel_path, size_bytes, language
FROM files
WHERE repo_id = ?
  AND (name LIKE ? ESCAPE '\' OR rel_path LIKE ? ESCAPE '\')
ORDER BY length(rel_path), rel_path COLLATE NOCASE
LIMIT ?;
```

Substring search cannot use `idx_files_name`, but on a 50k-file repository the scan is cheap and
bounded by `LIMIT`. Code-content search is implemented in Phase 5.1 over `code_chunks` (see §4.11).

### 4.8 Symbols for a file / by name (Phase 3)

```sql
-- File outline (ordered for display)
SELECT id, name, qualname, kind, parent_symbol_id,
       start_line, end_line, visibility, is_exported, parameters_json
FROM symbols
WHERE repo_id = ? AND file_id = ?
ORDER BY start_line, start_col, id;

-- Repository-wide name search (input escaped)
SELECT s.id, s.qualname, s.kind, f.rel_path, s.start_line
FROM symbols s
JOIN files f ON f.id = s.file_id
WHERE s.repo_id = ? AND s.name LIKE ? ESCAPE '\'
ORDER BY f.rel_path, s.start_line
LIMIT ?;
```

### 4.9 Imports and dependency status summary (Phase 3)

```sql
SELECT e.target_specifier AS module,
       e.imported_name, e.alias, e.import_type, e.is_type_only,
       e.status, e.confidence, e.resolution, e.reason,
       src.rel_path AS source_path, dst.rel_path AS target_path,
       e.line, e.col
FROM edges e
JOIN files src ON src.id = e.src_file_id
LEFT JOIN files dst ON dst.id = e.dst_file_id
WHERE e.repo_id = ? AND e.src_file_id = ?
  AND e.kind IN ('imports', 're_exports')
ORDER BY e.line, e.col, e.id;

-- Counts by status for a repository
SELECT status, COUNT(*) FROM edges
WHERE repo_id = ? AND kind IN ('imports', 're_exports')
GROUP BY status;
```

### 4.10 Graph view queries (Phase 4)

Phase 4 adds **no schema**. The graph is derived from `files` and `edges`:

```sql
-- Nodes (all repository files)
SELECT id, name, rel_path, dir_path, ext, language, symbol_count,
       import_count, parse_status, size_bytes
FROM files
WHERE repo_id = ?
ORDER BY rel_path COLLATE NOCASE;

-- Resolved local edges (declarations grouped in Python by src/dst)
SELECT id, src_file_id, dst_file_id, kind, target_specifier, imported_name,
       alias, import_type, is_type_only, status, confidence, resolution,
       reason, line
FROM edges
WHERE repo_id = ? AND kind IN ('imports', 're_exports')
ORDER BY src_file_id, line, id;

-- Non-resolved counts for node badges/statistics
SELECT status, COUNT(*) FROM edges
WHERE repo_id = ? AND kind IN ('imports', 're_exports')
GROUP BY status;
```

Degrees, weak components, isolated files, top inbound/outbound lists and neighborhoods are computed
in NetworkX over the cached `DiGraph`; SQLite remains authoritative. The cache key is
`(database file, repo_id, index_generation)`, so a completed index run invalidates it.

### 4.11 Source retrieval (Phase 5.1)

Phase 5.1 adds **no schema**: it populates the existing `code_chunks` table during parsing and
queries it through `code_chunks_fts`.

```sql
-- Chunk write (one row per 12-line window; triggers sync FTS5)
INSERT INTO code_chunks (
    repo_id, file_id, symbol_id, start_line, end_line, text,
    token_estimate, chunk_hash
) VALUES (?, ?, NULL, ?, ?, ?, ?, ?);

-- Code search (FTS5 BM25, repository scoped)
SELECT c.id, c.file_id, c.start_line, c.end_line, c.text,
       f.rel_path, f.name, f.language, f.size_bytes, f.mtime_ns,
       bm25(code_chunks_fts) AS bm
FROM code_chunks_fts
JOIN code_chunks c ON c.id = code_chunks_fts.rowid
JOIN files f       ON f.id = c.file_id
WHERE code_chunks_fts MATCH ?
  AND c.repo_id = ?
  AND (? IS NULL OR f.language = ? COLLATE NOCASE)
  AND (? = '' OR f.rel_path = ? OR f.rel_path LIKE ? ESCAPE '\')
ORDER BY bm, f.rel_path COLLATE NOCASE, c.start_line, c.id
LIMIT ? OFFSET ?;
```

Symbol search reuses `idx_symbols_name`/`idx_symbols_qual`; filename/path search reuses the `files`
table. Search results carry `file_id`, `rel_path`, chunk/symbol spans and `size_bytes`/`mtime_ns`, so
the reader can validate freshness without trusting stored paths alone.

`code_chunks` is deleted per file before re-insert (and cascades on file deletion), so repeated
scans cannot duplicate chunks. Files whose full content matches a credential pattern are never
chunked. No absolute path is stored or returned.

### 4.12 Context evidence (Phase 5.2)

Phase 5.2 adds **no schema**. It writes the full-file SHA-256 to the pre-existing
`files.content_hash` column during parsing and reads it back during validation:

```sql
-- Parsing: one hash per parsed file (raw bytes)
UPDATE files SET content_hash = ? WHERE id = ?;

-- Candidate identity + stored hash + generation
SELECT f.id, f.rel_path, f.language, f.size_bytes, f.mtime_ns, f.content_hash
FROM files f
WHERE f.repo_id = ? AND f.id IN (…);

-- Dependency bonus (resolved edges only)
SELECT src_file_id, COUNT(*) FROM edges
WHERE repo_id = ? AND status = 'resolved' AND src_file_id IN (…)
GROUP BY src_file_id;
```

`code_chunks.chunk_hash` is a hash of the **window text**, not the file, and is not used for
freshness. On every context request each unique candidate file is read at most once (≤ 1 MiB),
hashed and compared with `files.content_hash`. A mismatch, missing hash, missing file, permission
error, binary data or secret pattern excludes the evidence with an explicit status. Stale evidence is
never returned as valid and no automatic re-index is triggered.

Evidence is not persisted; it is a deterministic view over `files`, `symbols`, `code_chunks` and
`edges`. Context responses carry `index_generation`, and an optional expected-generation guard lets a
caller detect a concurrent rescan.

---

## 5. Migrations

- Files live in `apps/api/app/db/migrations/NNNN_name.sql`, applied in order inside a transaction.
- `schema_migrations` records each applied version; startup applies pending migrations and fails loudly
  rather than running with a mismatched schema.
- Destructive changes are forbidden in a migration; add columns/tables, backfill, then drop in a
  later numbered migration.
- Because the DB is derived data, `data/atlas.db` can always be deleted and rebuilt. This is the
  documented escape hatch and must stay true.

---

## 6. Scan lifecycle, publication and recovery

### 6.1 Main database and per-scan staging

The published index lives in `data/atlas.db` (WAL sidecars `atlas.db-wal`/`-shm`). A scan never
mutates it in place. Each scan creates a private SQLite file under the configured data directory
(default `data/staging/repo-{repo_id}-run-{run_id}.staging.db`), built with the same numbered migrations, so
staging rows use the identical schema. Only new and modified files, the complete directory set, and
re-resolved import edges for unchanged importers are written to staging; unchanged files are never
copied.

The staging file is removed when the scan ends, on success or failure. At startup, `sweep_staging()`
deletes any `repo-*-run-*.staging.db*` files left by a process that stopped mid-scan. Interrupted
`queued`/`running` runs are marked `failed`; a repository that already has a snapshot returns to
`ready`, otherwise it becomes `error`.

### 6.2 Incremental change detection

`app/indexer/change_detection.py` classifies files without touching the database:

- Every readable discovered file is hashed with SHA-256 over its raw bytes (`hash_file` streams in
  1 MiB chunks; `hash_source` produces the same digest). Hashing runs sequentially for small trees
  and in a bounded thread pool (up to 8 workers) otherwise; the digest and error handling are
  identical in both modes.
- Equality is decided only by content hash. Size and modification time are never proof of equality.
- New = observed path not in the published snapshot. Modified = observed hash differs from the
  stored hash. Unchanged = equal hashes. Deleted = published path not observed this scan.
- A stored `NULL` hash (a skipped/unsupported file, or a file whose parse previously failed) is not
  proof of prior content: a readable file with no hash is treated as modified and reprocessed.
- A file whose current hash cannot be computed is `unreadable`; it is never new, modified, unchanged
  or deleted, so its published record survives.
- Renames are paired only when a hash is unique among deleted paths and unique among new paths and
  is not shared by a retained file. Other duplicates are reported as delete + new and listed as
  ambiguous; a rename that also edits content is delete + new.
- A truncated discovery (`max_files`) suppresses all deletions, and paths under an unreadable
  directory are retained. A later complete scan converges to the correct state.

### 6.3 Staging and intelligence

New and modified files are inserted into staging with their content hash, metadata and parse status.
Intelligence parses only those staged files and writes symbols, chunks and import edges there.
Cross-file references use canonical repository-relative paths (`staged_edge_reference`) rather than
main-database ids; symbol parents use staging-local indexes.

When the file set changes, or a resolver-configuration file changes, import edges for unchanged
importers are replayed from the declarations stored in the published `edges` table and resolved
against the final path set. Source is not read or parsed for unchanged files. The canonical path set
is built once per scan and reused for every importer, and the staging edge-reference table is
created once per targets instance rather than once per importer. The resolver reads
`tsconfig.json`/`jsconfig.json` per importer directory; hashes of those files are stored in
`settings` under `resolver_config:{repo_id}` and any difference triggers the same re-resolution.

Directories are staged in full (plus retained rows for truncated or unreadable trees) because
publication replaces the repository's directory set.

### 6.4 Atomic publication

`app/indexer/publication.py` attaches staging to the main database and runs one `BEGIN IMMEDIATE`
transaction:

1. Verify the repository exists and `index_generation` still equals the scan's baseline.
2. Delete genuinely deleted paths (cascades to symbols, edges and chunks; FTS triggers fire).
3. Update modified files in place (ids preserved) and replace their symbols, chunks and outgoing
   edges.
4. Insert new files and map staged ids to main ids by `rel_path`.
5. Insert symbols (parents remapped through the natural key `(file_id, qualname, start_line)`),
   chunks, and edges resolved by endpoint path.
6. Replace directories and recompute `file_count`, `directory_count`, `supported_file_count`,
   `total_size_bytes`, `symbol_count`, `import_count`, `dependency_count`.
7. Mark the run `completed`, set the repository `ready`, and increment `index_generation`, all in the
   same commit.

Readers use WAL and therefore see either the previous snapshot or the new one, never a mixture.
GET/HEAD requests and the local-only POST read routes (context, AI preview, review preview) hold a
single deferred read transaction for the request. Any publication error rolls back the whole
transaction; nothing is partially visible. `SQLITE_BUSY`/`LOCKED` gets one bounded retry; generation
conflicts and missing repositories are never retried.

### 6.5 Failure and recovery

| Situation | Result |
| --- | --- |
| Failure before publication (discovery, hashing, staging, intelligence) | Staging is discarded; `index_runs.status='failed'`; the published snapshot and generation are unchanged; the repository stays `ready` when a snapshot exists, otherwise `error`; `scan_failed` is logged. |
| Cancellation accepted before publication | Staging is discarded; the run is marked `cancelled`; snapshot and generation are unchanged; status `ready`/`error` as above; `scan_cancelled` is logged. A request after publication has begun is reported as too late. |
| Publication failure | The transaction rolls back completely; run `failed`; the previous snapshot and aggregates are intact; repository `ready` if a snapshot existed, else `error`. |
| Failure after successful publication (config-hash store, unchanged-file mtime refresh, or any later step) | The committed snapshot is authoritative: the run stays `completed`, the repository `ready`, and the generation is unchanged. Failures are logged as `scan_post_publication_failed` with the operation; follow-up steps run independently and `scan_failed` is not emitted. The next scan repairs stale config metadata the same way a config change would. |
| Application restart during a scan | Startup reconciliation marks `queued`/`running` runs `failed`, returns repositories with a snapshot to `ready`, and sweeps orphan staging files. Live progress is lost with the process; `GET /repos/{id}/scan/progress` falls back to the latest `index_runs` row, so the failed/cancelled terminal state remains visible. |
| Repository deleted during a scan | Publication and status updates find no repository and do not recreate it; the run row is cascade-deleted with the repository. |
| Generation conflict | Publication refuses when `index_generation` no longer matches the baseline; status updates are generation-guarded so an older scan cannot overwrite a newer one. |

**Status values:** `index_runs.status` is one of `queued`, `running`, `completed`, `failed`,
`cancelled`. `repos.status` is `new`, `indexing`, `ready`, `error`.

### 6.6 Scan cancellation

Cancellation is cooperative, repository-scoped and run-scoped:

- `POST /api/v1/repos/{repo_id}/scan/cancel` with `{"run_id": <id>}`.
- `202` `{"status": "cancelling", "repo_id": .., "run_id": ..}` when the request matches the active
  run.
- `409 scan_cancellation_too_late` once publication has started; the scan finishes atomically.
- `409 stale_scan_run` when a different run is active (a delayed request for an older scan).
- `409 no_active_scan` when nothing is running; `404 repository_not_found` if the repository is gone.
- `422` for a missing or invalid body.

Checkpoints run between directories, before hashing each file, per intelligence page and file, and
at the publication gate. The gate and a cancellation request share one lock, so either the request
wins and nothing is published, or publication begins and later requests are too late. The worker is
never terminated. In the UI, "Cancel scan" appears only for a known run id, becomes "Cancelling…"
after acceptance, polling continues, the live card states that cancellation was requested and that
the published index remains available, `cancelled` is terminal, and responses for superseded run ids
are ignored.

### 6.7 Identifier generation protection

File, symbol and edge ids are SQLite rowids and are not guaranteed to be permanently stable across
scans. Endpoints that accept ids take an optional `generation`:

- `GET /repos/{id}/impact` (`symbol_id`, `generation`)
- `GET /repos/{id}/graph/nodes/{file_id}` (`generation`)
- `GET /repos/{id}/graph/neighborhood` (`file_id`, `generation`)

A supplied generation that differs from the repository's current `index_generation` returns
`409 stale_generation`; omitting it preserves the previous behaviour. AI evidence and review reports
are validated against the current generation and file content hash and never trust a bare id across
a publication.

### 6.8 Live scan progress is not persisted

`GET /api/v1/repos/{repo_id}/scan/progress` reports operational telemetry for the newest run:

- phase (`queued`, `discovering`, `hashing`, `classifying`, `staging`, `parsing`,
  `resolving_imports`, `publishing`, then `completed`/`failed`/`cancelled`) and elapsed time;
- live counters (`files_discovered`, `files_hashed`, `files_staged`, `files_parsed`,
  `files_parse_failed`, `symbols_extracted`, `imports_extracted`, `dependencies_resolved`);
- `cancellation_requested` and `publication_started` flags;
- a safe `error_code`/`error_message` for failures.

This state lives in a per-repository in-memory store keyed by `run_id`. It is deliberately not a
table and is not written in the publication transaction, so it cannot change `index_generation` or
the reader snapshot. Updates for a superseded run are ignored; counters are monotonic; terminal
states never revert. Percentages are only rendered by the UI when a real denominator exists (files
discovered during hashing, staged files during parsing); other phases stay indeterminate rather than
inventing a total.

After a restart the in-memory state is empty. The endpoint then reconstructs a terminal payload from
the latest `index_runs` row, which startup reconciliation has already settled. Final publication
statistics remain in `index_runs` and are not the same thing as the live counters: live work can
include files that are later skipped or fail to parse, and live state never commits anything.

### 6.9 Function call edges and incremental refresh

Call edges are written only after a file's symbols and import edges are staged. The staging database
holds:

- `staged_call_site` — raw extracted call sites with source path, caller `qualname`/`start_line`,
  callee text/name, qualifier, call type and location;
- `staged_call_reference` — the caller/callee symbol spans used to map a staged edge to published
  symbols at publication time.

Resolution reads the complete final symbol set (published symbols for unchanged files plus staged
symbols for changed files) and explicit import bindings. A resolved call writes
`dst_file_id`/`dst_symbol_id`, `status='resolved'`, confidence and a resolution strategy. An
ambiguous or unresolved call writes no destination and remains visible to the API as an unresolved
call site.

Incremental rules:

| Change | Call-graph effect |
| --- | --- |
| Caller file content changes | Its symbols and call sites are rebuilt in staging. |
| Callee file content changes | Unchanged callers whose call edges target it are re-parsed for call sites only; their imports/symbols are not rewritten. |
| Callee function renamed/deleted | Affected callers are re-parsed; the call becomes unresolved rather than keeping a stale destination. |
| Import changed | The caller is a modified file and its calls are re-resolved against the new binding. |
| File added/deleted/renamed | Importers are re-resolved; unresolved callers are retried and affected callers rebuilt. |
| File deleted | Its call edges cascade-delete; incoming callers are re-parsed to unresolved edges. |
| Unchanged scan | No call rows are staged; published call edges are untouched. |

Publication deletes call edges only for source paths staged again, maps path/symbol-span references
to published ids, and degrades a resolved edge to unresolved if its target symbol is missing. It runs
inside the same `BEGIN IMMEDIATE` transaction as the rest of the snapshot, so readers never observe a
partial call graph and cancellation/failure preserves the previous one.

Call impact traverses reverse resolved call edges only. Unresolved call sites are reported separately
and never treated as proof of a caller relationship. Dynamic dispatch, reflection, callbacks,
monkey-patching and runtime-generated functions are outside static resolution.

### 6.10 Test discovery and test-impact mapping are derived

Phase 9.7 adds **no tables and no migration**. Test identity and test→function relationships are
derived from existing rows:

- test files are discovered from `files.rel_path` naming/directory conventions;
- Python test cases are `symbols` rows named `test_*`;
- JavaScript/TypeScript test declarations are read from indexed test source with Tree-sitter;
- production reachability follows the same resolved `edges.kind='calls'` rows as the function graph.

Test relationships are not written to `edges`: a test callback is not a stable production symbol, and
duplicating the call graph would create stale relations after renames/import changes. Instead, one
immutable catalog is cached per `(database, repo_id, index_generation)` and rebuilt after publication
or repository deletion. There is therefore no partial test graph to publish, and atomic
cancellation/failure semantics are inherited from the call graph itself.

Incremental behaviour is inherited: new/modified/deleted test files change `symbols`/`edges` through
normal publication; the generation bump invalidates the catalog. A production function change
refreshes call edges as described in §6.9, so test mapping follows automatically. Unresolved test
calls are counted and displayed, never turned into coverage. No test is executed and no test command
is run by the database or indexer.

### 6.11 Runtime coverage evidence and freshness

Coverage imports are aggregate evidence. `coverage_lines` stores only lines reported by the coverage
tool; comments, blank lines and un-reported non-executable lines are never inferred as uncovered.
Line ownership goes to the most specific enclosing `symbols` span (function/method), so nested
functions do not inflate a parent's status.

Function status vocabulary:

- `COVERED` — every reported overlapping executable line was executed.
- `PARTIALLY_COVERED` — some reported overlapping lines executed, some not.
- `UNCOVERED` — reported overlapping lines exist and none executed.
- `NO_EVIDENCE` — no reported executable line overlaps the function.
- `INSUFFICIENT_EVIDENCE` — source mapping is unavailable/unreliable (e.g. unmatched file).

Report freshness is computed at read time from the report's `index_generation`, matched file
`content_hash` values and optional Git revision:

- `CURRENT` — generation/hashes/revision agree.
- `STALE` — generation changed, a matched file hash changed, or the revision differs.
- `PARTIALLY_MATCHED` — matched evidence is current but some report files are unmatched.
- `UNKNOWN_REVISION` — revision is unavailable or not a comparable commit id.

Import time alone never makes evidence current. Aggregate coverage is not per-test attribution and
does not prove assertion quality, branch correctness or behavioural correctness.

## 7. Size expectations (8 GB machine, MVP)

| Repo size | files | symbols | edges | DB estimate |
| --- | --- | --- | --- | --- |
| Small library | 200 | ~1,500 | ~1,000 | < 10 MB |
| Typical app | 2,000 | ~15,000 | ~10,000 | 40–90 MB |
| Large monorepo | 20,000 | ~150,000 | ~120,000 | 400 MB–1 GB |

At the large end, FTS content dominates. Mitigations already designed in: file size cap, chunk cap,
ignore lists, and the ability to drop `code_chunks` for a repo while keeping the graph.
