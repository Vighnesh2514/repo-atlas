-- 0002_repository_explorer.sql — repository registration + file metadata (Phase 2).
--
-- Additive only: no table is recreated and no existing column is dropped.
-- Canonical reference: docs/DATABASE.md.

-- Aggregate counts kept denormalised on the repository row for cheap listing.
ALTER TABLE repos ADD COLUMN file_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN directory_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN supported_file_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN total_size_bytes INTEGER NOT NULL DEFAULT 0;

-- Why a file is stored but not readable/parseable: 'unsupported' | 'too_large'.
-- NULL means the file is a supported source file awaiting Phase 3 parsing.
ALTER TABLE files ADD COLUMN skip_reason TEXT;

-- Scan progress and honest counters for skipped content.
ALTER TABLE index_runs ADD COLUMN directories_seen INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN skipped_directories INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN skipped_files INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN truncated INTEGER NOT NULL DEFAULT 0;

-- Directories are stored explicitly so empty folders exist in the tree and
-- child lookups stay O(children) instead of scanning descendant file rows.
CREATE TABLE directories (
    id              INTEGER PRIMARY KEY,
    repo_id         INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    rel_path        TEXT    NOT NULL,
    parent_path     TEXT    NOT NULL,
    name            TEXT    NOT NULL,
    depth           INTEGER NOT NULL DEFAULT 0,
    file_count      INTEGER NOT NULL DEFAULT 0,
    child_dir_count INTEGER NOT NULL DEFAULT 0,
    UNIQUE (repo_id, rel_path)
);

CREATE INDEX idx_dirs_parent ON directories (repo_id, parent_path);

-- File-name search (`LIKE '%…%'` cannot use this index, but equality and
-- prefix lookups can; the index also keeps name filters cheap on big repos).
CREATE INDEX idx_files_name ON files (repo_id, name);
