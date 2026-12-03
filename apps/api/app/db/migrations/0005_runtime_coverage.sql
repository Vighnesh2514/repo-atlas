-- 0005_runtime_coverage.sql — imported aggregate coverage evidence (Phase 9.8).
--
-- Additive only. Coverage reports are derived evidence: they never modify
-- repository files or the published index. Multiple reports are retained; one
-- active report per repository supplies the default summary.

CREATE TABLE coverage_reports (
    id                 INTEGER PRIMARY KEY,
    repo_id            INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    format             TEXT    NOT NULL
                       CHECK (format IN ('coverage_xml','cobertura','lcov')),
    source_name        TEXT,
    revision           TEXT,
    report_timestamp   TEXT,
    imported_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    index_generation   INTEGER NOT NULL,
    is_active          INTEGER NOT NULL DEFAULT 1,
    matched_files      INTEGER NOT NULL DEFAULT 0,
    unmatched_files    INTEGER NOT NULL DEFAULT 0,
    executable_lines   INTEGER NOT NULL DEFAULT 0,
    covered_lines      INTEGER NOT NULL DEFAULT 0,
    uncovered_lines    INTEGER NOT NULL DEFAULT 0,
    branch_covered     INTEGER NOT NULL DEFAULT 0,
    branch_total       INTEGER NOT NULL DEFAULT 0,
    summary_json       TEXT    NOT NULL DEFAULT '{}',
    warnings_json      TEXT    NOT NULL DEFAULT '[]'
);

CREATE INDEX idx_coverage_reports_repo
    ON coverage_reports (repo_id, imported_at DESC, id DESC);
CREATE INDEX idx_coverage_reports_active
    ON coverage_reports (repo_id, is_active, id DESC);

CREATE TABLE coverage_files (
    id               INTEGER PRIMARY KEY,
    report_id        INTEGER NOT NULL REFERENCES coverage_reports(id) ON DELETE CASCADE,
    repo_id          INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    file_id          INTEGER REFERENCES files(id) ON DELETE SET NULL,
    rel_path         TEXT    NOT NULL,
    content_hash     TEXT,
    matched          INTEGER NOT NULL DEFAULT 0,
    executable_lines INTEGER NOT NULL DEFAULT 0,
    covered_lines    INTEGER NOT NULL DEFAULT 0,
    uncovered_lines  INTEGER NOT NULL DEFAULT 0,
    branch_covered   INTEGER NOT NULL DEFAULT 0,
    branch_total     INTEGER NOT NULL DEFAULT 0,
    line_rate        REAL,
    warnings_json    TEXT    NOT NULL DEFAULT '[]',
    UNIQUE (report_id, rel_path)
);

CREATE INDEX idx_coverage_files_report ON coverage_files (report_id, rel_path);
CREATE INDEX idx_coverage_files_file ON coverage_files (report_id, file_id);

CREATE TABLE coverage_lines (
    report_id  INTEGER NOT NULL REFERENCES coverage_reports(id) ON DELETE CASCADE,
    repo_id    INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    file_id    INTEGER REFERENCES files(id) ON DELETE SET NULL,
    rel_path   TEXT    NOT NULL,
    line       INTEGER NOT NULL,
    hits       INTEGER,
    covered    INTEGER NOT NULL,
    PRIMARY KEY (report_id, rel_path, line)
);

CREATE INDEX idx_coverage_lines_file ON coverage_lines (report_id, file_id, line);

CREATE TABLE coverage_functions (
    id               INTEGER PRIMARY KEY,
    report_id        INTEGER NOT NULL REFERENCES coverage_reports(id) ON DELETE CASCADE,
    repo_id          INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    file_id          INTEGER REFERENCES files(id) ON DELETE SET NULL,
    symbol_id        INTEGER REFERENCES symbols(id) ON DELETE SET NULL,
    rel_path         TEXT    NOT NULL,
    name             TEXT    NOT NULL,
    qualname         TEXT    NOT NULL,
    kind             TEXT    NOT NULL,
    start_line       INTEGER NOT NULL,
    end_line         INTEGER NOT NULL,
    status           TEXT    NOT NULL
                     CHECK (status IN ('COVERED','PARTIALLY_COVERED','UNCOVERED',
                                       'NO_EVIDENCE','INSUFFICIENT_EVIDENCE')),
    executable_lines INTEGER NOT NULL DEFAULT 0,
    covered_lines    INTEGER NOT NULL DEFAULT 0,
    uncovered_lines  INTEGER NOT NULL DEFAULT 0,
    line_rate        REAL,
    mapping_confidence TEXT NOT NULL DEFAULT 'verified',
    warnings_json    TEXT    NOT NULL DEFAULT '[]',
    UNIQUE (report_id, rel_path, qualname, start_line)
);

CREATE INDEX idx_coverage_functions_report ON coverage_functions (report_id, rel_path);
CREATE INDEX idx_coverage_functions_symbol ON coverage_functions (report_id, symbol_id);
