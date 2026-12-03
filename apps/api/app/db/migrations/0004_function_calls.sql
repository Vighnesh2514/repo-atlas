-- 0004_function_calls.sql — function-level call graph (Phase 9.6).
--
-- Additive only: call edges use the existing `edges` columns (kind='calls',
-- src_symbol_id, dst_symbol_id, status, line, col). These partial indexes keep
-- caller/callee traversal bounded without touching existing rows.

CREATE INDEX IF NOT EXISTS idx_edges_src_symbol
    ON edges (repo_id, src_symbol_id)
    WHERE src_symbol_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_edges_dst_symbol
    ON edges (repo_id, dst_symbol_id)
    WHERE dst_symbol_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_edges_call_dst
    ON edges (repo_id, kind, dst_symbol_id)
    WHERE kind = 'calls' AND dst_symbol_id IS NOT NULL;
