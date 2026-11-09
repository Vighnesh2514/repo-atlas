-- 0003_code_intelligence.sql — symbol + import intelligence (Phase 3).
--
-- Additive only. No Phase 1/2 table is recreated and no data is dropped.

-- Symbol metadata extracted from the AST.
ALTER TABLE symbols ADD COLUMN visibility TEXT;
ALTER TABLE symbols ADD COLUMN parameters_json TEXT;
ALTER TABLE symbols ADD COLUMN language TEXT;

-- Import declaration detail on top of the existing edge model.
-- status is the Phase 3 resolution vocabulary: resolved | unresolved | external | ambiguous.
ALTER TABLE edges ADD COLUMN status TEXT NOT NULL DEFAULT 'resolved';
ALTER TABLE edges ADD COLUMN import_type TEXT;
ALTER TABLE edges ADD COLUMN imported_name TEXT;
ALTER TABLE edges ADD COLUMN alias TEXT;
ALTER TABLE edges ADD COLUMN is_type_only INTEGER NOT NULL DEFAULT 0;

-- Per-file intelligence counters.
ALTER TABLE files ADD COLUMN symbol_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE files ADD COLUMN import_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE files ADD COLUMN parse_duration_ms INTEGER;

-- Repository-wide aggregates for cheap listing.
ALTER TABLE repos ADD COLUMN symbol_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN import_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE repos ADD COLUMN dependency_count INTEGER NOT NULL DEFAULT 0;

-- Index run progress for the parse phase.
ALTER TABLE index_runs ADD COLUMN files_parsed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN files_parse_failed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN symbols_extracted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN imports_extracted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE index_runs ADD COLUMN dependencies_resolved INTEGER NOT NULL DEFAULT 0;

CREATE INDEX idx_symbols_kind ON symbols (repo_id, kind);
CREATE INDEX idx_edges_status ON edges (repo_id, status);
CREATE INDEX idx_edges_imported ON edges (repo_id, imported_name);
