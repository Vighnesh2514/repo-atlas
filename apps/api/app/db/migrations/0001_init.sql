-- 0001_init.sql — initial RepoAtlas schema.
-- Canonical reference: docs/DATABASE.md. Keep the two in sync.
--
-- This database is derived data. Deleting data/atlas.db and re-indexing is
-- always a safe recovery path, so this migration may assume an empty database.
-- Ordering note: `index_runs` is created before `files` because `files` holds
-- a foreign key to it (SQLite resolves FK targets lazily, but explicit ordering
-- keeps the script readable and portable).

CREATE TABLE repos (
    id                INTEGER PRIMARY KEY,
    name              TEXT    NOT NULL,
    root_path         TEXT    NOT NULL UNIQUE,
    is_git            INTEGER NOT NULL DEFAULT 0,
    git_branch        TEXT,
    default_ignore    INTEGER NOT NULL DEFAULT 1,
    index_generation  INTEGER NOT NULL DEFAULT 0,
    status            TEXT    NOT NULL DEFAULT 'new'
                      CHECK (status IN ('new','indexing','ready','error')),
    last_indexed_at   TEXT,
    created_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE index_runs (
    id              INTEGER PRIMARY KEY,
    repo_id         INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    status          TEXT    NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued','running','completed','failed','cancelled')),
    trigger         TEXT    NOT NULL DEFAULT 'manual'
                    CHECK (trigger IN ('manual','startup','incremental')),
    started_at      TEXT,
    finished_at     TEXT,
    files_seen      INTEGER NOT NULL DEFAULT 0,
    files_indexed   INTEGER NOT NULL DEFAULT 0,
    files_unchanged INTEGER NOT NULL DEFAULT 0,
    files_skipped   INTEGER NOT NULL DEFAULT 0,
    files_failed    INTEGER NOT NULL DEFAULT 0,
    error_message   TEXT
);

CREATE INDEX idx_runs_repo ON index_runs (repo_id, started_at DESC);

CREATE TABLE files (
    id            INTEGER PRIMARY KEY,
    repo_id       INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    rel_path      TEXT    NOT NULL,
    dir_path      TEXT    NOT NULL DEFAULT '',
    name          TEXT    NOT NULL,
    ext           TEXT    NOT NULL DEFAULT '',
    language      TEXT,
    size_bytes    INTEGER NOT NULL DEFAULT 0,
    mtime_ns      INTEGER NOT NULL DEFAULT 0,
    content_hash  TEXT,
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

CREATE INDEX idx_files_dir      ON files (repo_id, dir_path);
CREATE INDEX idx_files_language ON files (repo_id, language);
CREATE INDEX idx_files_hash     ON files (repo_id, content_hash);
CREATE INDEX idx_files_status   ON files (repo_id, parse_status);

CREATE TABLE symbols (
    id               INTEGER PRIMARY KEY,
    repo_id          INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    file_id          INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    parent_symbol_id INTEGER REFERENCES symbols(id) ON DELETE CASCADE,
    name             TEXT    NOT NULL,
    qualname         TEXT    NOT NULL,
    kind             TEXT    NOT NULL
                     CHECK (kind IN ('function','method','class','interface','type_alias',
                                     'enum','variable','module','decorator')),
    start_line       INTEGER NOT NULL,
    start_col        INTEGER NOT NULL,
    end_line         INTEGER NOT NULL,
    end_col          INTEGER NOT NULL,
    signature        TEXT,
    is_exported      INTEGER NOT NULL DEFAULT 0,
    doc              TEXT,
    UNIQUE (file_id, qualname, start_line)
);

CREATE INDEX idx_symbols_file ON symbols (file_id, start_line);
CREATE INDEX idx_symbols_name ON symbols (repo_id, name);
CREATE INDEX idx_symbols_qual ON symbols (repo_id, qualname);

CREATE TABLE edges (
    id               INTEGER PRIMARY KEY,
    repo_id          INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    src_file_id      INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    src_symbol_id    INTEGER REFERENCES symbols(id) ON DELETE CASCADE,
    dst_file_id      INTEGER REFERENCES files(id) ON DELETE CASCADE,
    dst_symbol_id    INTEGER REFERENCES symbols(id) ON DELETE CASCADE,
    kind             TEXT    NOT NULL
                     CHECK (kind IN ('imports','re_exports','imports_symbol','extends',
                                     'implements','calls','references')),
    target_specifier TEXT    NOT NULL,
    target_kind      TEXT    NOT NULL DEFAULT 'file'
                     CHECK (target_kind IN ('file','package','unresolved')),
    confidence       TEXT    NOT NULL
                     CHECK (confidence IN ('verified','estimated')),
    resolution       TEXT    NOT NULL
                     CHECK (resolution IN ('relative','tsconfig_paths','baseurl','index_file',
                                           'package_entry','python_module','same_file',
                                           'name_match','dynamic','unknown')),
    reason           TEXT,
    line             INTEGER NOT NULL,
    col              INTEGER NOT NULL,
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX idx_edges_src    ON edges (repo_id, src_file_id, kind);
CREATE INDEX idx_edges_dst    ON edges (repo_id, dst_file_id, kind);
CREATE INDEX idx_edges_target ON edges (repo_id, target_kind);
CREATE INDEX idx_edges_conf   ON edges (repo_id, confidence);

CREATE TABLE code_chunks (
    id             INTEGER PRIMARY KEY,
    repo_id        INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    file_id        INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    symbol_id      INTEGER REFERENCES symbols(id) ON DELETE CASCADE,
    start_line     INTEGER NOT NULL,
    end_line       INTEGER NOT NULL,
    text           TEXT    NOT NULL,
    token_estimate INTEGER NOT NULL DEFAULT 0,
    chunk_hash     TEXT    NOT NULL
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
    citations_json  TEXT,
    provider        TEXT,
    model           TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX idx_messages_conv ON messages (conversation_id, id);

CREATE TABLE settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
