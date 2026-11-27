/**
 * Phase 8.2 change impact API client with runtime validation.
 *
 * The browser only receives repository-relative paths and structured impact
 * metadata. Every rendered field is validated before it reaches the UI.
 */

import { ApiError, apiFetch } from "@/lib/api/client";
import { parseImpactNode, type ImpactNode } from "@/lib/api/impact";

export const CHANGE_IMPACT_TIMEOUT_MS = 30_000;

export type FreshnessState = "current" | "partially_current" | "stale" | "unavailable";
export type SymbolChange = "added" | "modified" | "deleted" | "renamed";
export type TestEvidence = "discovered" | "heuristic";

export interface ChangedSymbol {
  name: string;
  qualname: string;
  kind: string;
  start_line: number;
  end_line: number;
  signature: string | null;
  is_exported: boolean;
  change: SymbolChange;
  ambiguous: boolean;
  old_name: string | null;
  old_qualname: string | null;
  old_start_line: number | null;
  old_end_line: number | null;
  old_signature: string | null;
}

export interface SymbolAnalysis {
  status: "complete" | "partial" | "unavailable";
  reason: string | null;
  base_available: boolean;
  current_available: boolean;
  language: string | null;
  added: ChangedSymbol[];
  modified: ChangedSymbol[];
  deleted: ChangedSymbol[];
  renamed: ChangedSymbol[];
  counts: {
    added: number;
    modified: number;
    deleted: number;
    renamed: number;
    total: number;
  };
  truncated: boolean;
}

export interface ChangedFile {
  path: string;
  old_path: string | null;
  change_type: string;
  staged: boolean;
  unstaged: boolean;
  untracked: boolean;
  binary: boolean;
  additions: number | null;
  deletions: number | null;
  index_state: string;
  indexed: boolean;
  warnings: string[];
  symbol_analysis: SymbolAnalysis;
}

export interface StaleFile {
  path: string;
  reason: string;
  components: string[];
}

export interface Freshness {
  state: FreshnessState;
  checked_files: number;
  total_indexed_files: number;
  stale_count: number;
  stale_files: StaleFile[];
  truncated: boolean;
  scan_in_progress: boolean;
  reindex_recommended: boolean;
  generation: number;
  last_indexed_at: string | null;
  content_verified: boolean;
  verified_files: number;
  hash_checked_files: number;
  hash_budget_bytes: number;
  message: string;
}

export interface ChangeImpactNode extends ImpactNode {
  impacted_by: string[];
  confidence: "verified" | "estimated";
  changed_file: boolean;
  evidence: "static_import";
}

export interface DependencyChain {
  seed_path: string;
  dependent_path: string;
  chain: string[];
  depth: number;
  confidence: "verified" | "estimated";
  relationship: string;
}

export interface SuggestedTest {
  path: string;
  evidence: TestEvidence;
  reasons: string[];
  confidence: "verified" | "estimated" | "heuristic";
  direct: boolean;
  depth: number;
  dependency_chain: string[];
  impacted_by: string[];
}

export interface ChangeImpactSummary {
  changed_file_count: number;
  changed_symbol_count: number;
  added_symbol_count: number;
  modified_symbol_count: number;
  deleted_symbol_count: number;
  renamed_symbol_count: number;
  direct_count: number;
  indirect_count: number;
  affected_count: number;
  test_count: number;
  discovered_test_count: number;
  heuristic_test_count: number;
  max_depth_reached: number;
  cycle_detected: boolean;
  partial: boolean;
  truncated: boolean;
  impact_verified: boolean;
  freshness_state: string;
  ranking_note: string;
}

export interface ChangeImpactMeta {
  max_changed_files: number;
  returned_changed_files: number;
  max_symbols_per_file: number;
  returned_symbols: number;
  max_depth: number;
  max_nodes: number;
  max_edges: number;
  returned_nodes: number;
  max_chains: number;
  returned_chains: number;
  max_tests: number;
  returned_tests: number;
  changed_truncated: boolean;
  symbols_truncated: boolean;
  seeds_truncated: boolean;
  impact_truncated: boolean;
  tests_truncated: boolean;
  truncated: boolean;
  warnings: string[];
  suggestion: string | null;
}

export interface ChangeImpactReport {
  repo_id: number;
  generation: number;
  git: {
    branch: string | null;
    head: string | null;
    head_short: string | null;
    detached: boolean;
    empty_repo: boolean;
    base_revision: string | null;
  };
  freshness: Freshness;
  changed_files: ChangedFile[];
  direct_dependents: ChangeImpactNode[];
  indirect_dependents: ChangeImpactNode[];
  dependency_chains: DependencyChain[];
  suggested_tests: SuggestedTest[];
  cycle_groups: string[][];
  summary: ChangeImpactSummary;
  limitations: string[];
  meta: ChangeImpactMeta;
}

function asRecord(value: unknown, what: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ApiError(`Unexpected ${what} response from the API.`);
  }
  return value as Record<string, unknown>;
}

function asString(value: unknown, what: string): string {
  if (typeof value !== "string") {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asNullableString(value: unknown, what: string): string | null {
  return value === null ? null : asString(value, what);
}

function asNumber(value: unknown, what: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asNullableNumber(value: unknown, what: string): number | null {
  return value === null ? null : asNumber(value, what);
}

function asBoolean(value: unknown, what: string): boolean {
  if (typeof value !== "boolean") {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asArray(value: unknown, what: string): unknown[] {
  if (!Array.isArray(value)) {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asStringArray(value: unknown, what: string): string[] {
  return asArray(value, what).map((item) => asString(item, what));
}

function parseChangedSymbol(value: unknown): ChangedSymbol {
  const record = asRecord(value, "changed symbol");
  const change = asString(record.change, "symbol change");
  if (!["added", "modified", "deleted", "renamed"].includes(change)) {
    throw new ApiError("The API returned an invalid symbol change type.");
  }
  return {
    name: asString(record.name, "symbol name"),
    qualname: asString(record.qualname, "symbol qualified name"),
    kind: asString(record.kind, "symbol kind"),
    start_line: asNumber(record.start_line, "symbol start line"),
    end_line: asNumber(record.end_line, "symbol end line"),
    signature: asNullableString(record.signature, "symbol signature"),
    is_exported: asBoolean(record.is_exported, "symbol export flag"),
    change: change as SymbolChange,
    ambiguous: asBoolean(record.ambiguous, "symbol ambiguity"),
    old_name: asNullableString(record.old_name, "old symbol name"),
    old_qualname: asNullableString(record.old_qualname, "old symbol qualified name"),
    old_start_line: asNullableNumber(record.old_start_line, "old symbol start line"),
    old_end_line: asNullableNumber(record.old_end_line, "old symbol end line"),
    old_signature: asNullableString(record.old_signature, "old symbol signature"),
  };
}

function parseSymbolAnalysis(value: unknown): SymbolAnalysis {
  const record = asRecord(value, "symbol analysis");
  const status = asString(record.status, "symbol analysis status");
  if (!["complete", "partial", "unavailable"].includes(status)) {
    throw new ApiError("The API returned an invalid symbol analysis status.");
  }
  const counts = asRecord(record.counts, "symbol counts");
  return {
    status: status as SymbolAnalysis["status"],
    reason: asNullableString(record.reason, "symbol analysis reason"),
    base_available: asBoolean(record.base_available, "base availability"),
    current_available: asBoolean(record.current_available, "current availability"),
    language: asNullableString(record.language, "symbol language"),
    added: asArray(record.added, "added symbols").map(parseChangedSymbol),
    modified: asArray(record.modified, "modified symbols").map(parseChangedSymbol),
    deleted: asArray(record.deleted, "deleted symbols").map(parseChangedSymbol),
    renamed: asArray(record.renamed, "renamed symbols").map(parseChangedSymbol),
    counts: {
      added: asNumber(counts.added, "added symbol count"),
      modified: asNumber(counts.modified, "modified symbol count"),
      deleted: asNumber(counts.deleted, "deleted symbol count"),
      renamed: asNumber(counts.renamed, "renamed symbol count"),
      total: asNumber(counts.total, "total symbol count"),
    },
    truncated: asBoolean(record.truncated, "symbol truncation"),
  };
}

function parseChangedFile(value: unknown): ChangedFile {
  const record = asRecord(value, "changed file");
  return {
    path: asString(record.path, "changed file path"),
    old_path: asNullableString(record.old_path, "changed file old path"),
    change_type: asString(record.change_type, "change type"),
    staged: asBoolean(record.staged, "staged flag"),
    unstaged: asBoolean(record.unstaged, "unstaged flag"),
    untracked: asBoolean(record.untracked, "untracked flag"),
    binary: asBoolean(record.binary, "binary flag"),
    additions: asNullableNumber(record.additions, "additions"),
    deletions: asNullableNumber(record.deletions, "deletions"),
    index_state: asString(record.index_state, "index state"),
    indexed: asBoolean(record.indexed, "indexed flag"),
    warnings: asStringArray(record.warnings, "changed file warnings"),
    symbol_analysis: parseSymbolAnalysis(record.symbol_analysis),
  };
}

function parseStaleFile(value: unknown): StaleFile {
  const record = asRecord(value, "stale file");
  return {
    path: asString(record.path, "stale file path"),
    reason: asString(record.reason, "stale file reason"),
    components: asStringArray(record.components, "stale components"),
  };
}

function parseFreshness(value: unknown): Freshness {
  const record = asRecord(value, "freshness");
  const state = asString(record.state, "freshness state");
  if (!["current", "partially_current", "stale", "unavailable"].includes(state)) {
    throw new ApiError("The API returned an invalid freshness state.");
  }
  return {
    state: state as FreshnessState,
    checked_files: asNumber(record.checked_files, "checked files"),
    total_indexed_files: asNumber(record.total_indexed_files, "total indexed files"),
    stale_count: asNumber(record.stale_count, "stale file count"),
    stale_files: asArray(record.stale_files, "stale files").map(parseStaleFile),
    truncated: asBoolean(record.truncated, "freshness truncation"),
    scan_in_progress: asBoolean(record.scan_in_progress, "scan in progress"),
    reindex_recommended: asBoolean(record.reindex_recommended, "reindex recommendation"),
    generation: asNumber(record.generation, "freshness generation"),
    last_indexed_at: asNullableString(record.last_indexed_at, "last indexed time"),
    content_verified: asBoolean(record.content_verified, "content verification flag"),
    verified_files: asNumber(record.verified_files, "verified files"),
    hash_checked_files: asNumber(record.hash_checked_files, "hash-checked files"),
    hash_budget_bytes: asNumber(record.hash_budget_bytes, "hash budget bytes"),
    message: asString(record.message, "freshness message"),
  };
}

function parseImpactNodeWithEvidence(value: unknown): ChangeImpactNode {
  const record = asRecord(value, "change impact node");
  const confidence = asString(record.confidence, "impact confidence");
  if (confidence !== "verified" && confidence !== "estimated") {
    throw new ApiError("The API returned an invalid impact confidence.");
  }
  const evidence = asString(record.evidence, "impact evidence");
  if (evidence !== "static_import") {
    throw new ApiError("The API returned an invalid impact evidence type.");
  }
  return {
    ...parseImpactNode(value),
    impacted_by: asStringArray(record.impacted_by, "impact seeds"),
    confidence,
    changed_file: asBoolean(record.changed_file, "changed file flag"),
    evidence,
  };
}

function parseChain(value: unknown): DependencyChain {
  const record = asRecord(value, "dependency chain");
  const confidence = asString(record.confidence, "chain confidence");
  if (confidence !== "verified" && confidence !== "estimated") {
    throw new ApiError("The API returned an invalid chain confidence.");
  }
  return {
    seed_path: asString(record.seed_path, "chain seed"),
    dependent_path: asString(record.dependent_path, "chain dependent"),
    chain: asStringArray(record.chain, "chain path"),
    depth: asNumber(record.depth, "chain depth"),
    confidence,
    relationship: asString(record.relationship, "chain relationship"),
  };
}

function parseSuggestedTest(value: unknown): SuggestedTest {
  const record = asRecord(value, "suggested test");
  const evidence = asString(record.evidence, "test evidence");
  if (evidence !== "discovered" && evidence !== "heuristic") {
    throw new ApiError("The API returned an invalid test evidence type.");
  }
  const confidence = asString(record.confidence, "test confidence");
  if (!["verified", "estimated", "heuristic"].includes(confidence)) {
    throw new ApiError("The API returned an invalid test confidence.");
  }
  return {
    path: asString(record.path, "test path"),
    evidence,
    reasons: asStringArray(record.reasons, "test reasons"),
    confidence: confidence as SuggestedTest["confidence"],
    direct: asBoolean(record.direct, "test direct flag"),
    depth: asNumber(record.depth, "test depth"),
    dependency_chain: asStringArray(record.dependency_chain, "test dependency chain"),
    impacted_by: asStringArray(record.impacted_by, "test impact seeds"),
  };
}

function parseSummary(value: unknown): ChangeImpactSummary {
  const record = asRecord(value, "change impact summary");
  return {
    changed_file_count: asNumber(record.changed_file_count, "changed file count"),
    changed_symbol_count: asNumber(record.changed_symbol_count, "changed symbol count"),
    added_symbol_count: asNumber(record.added_symbol_count, "added symbol count"),
    modified_symbol_count: asNumber(record.modified_symbol_count, "modified symbol count"),
    deleted_symbol_count: asNumber(record.deleted_symbol_count, "deleted symbol count"),
    renamed_symbol_count: asNumber(record.renamed_symbol_count, "renamed symbol count"),
    direct_count: asNumber(record.direct_count, "direct count"),
    indirect_count: asNumber(record.indirect_count, "indirect count"),
    affected_count: asNumber(record.affected_count, "affected count"),
    test_count: asNumber(record.test_count, "test count"),
    discovered_test_count: asNumber(record.discovered_test_count, "discovered test count"),
    heuristic_test_count: asNumber(record.heuristic_test_count, "heuristic test count"),
    max_depth_reached: asNumber(record.max_depth_reached, "max depth"),
    cycle_detected: asBoolean(record.cycle_detected, "cycle flag"),
    partial: asBoolean(record.partial, "partial flag"),
    truncated: asBoolean(record.truncated, "truncated flag"),
    impact_verified: asBoolean(record.impact_verified, "verified flag"),
    freshness_state: asString(record.freshness_state, "freshness state"),
    ranking_note: asString(record.ranking_note, "ranking note"),
  };
}

function parseMeta(value: unknown): ChangeImpactMeta {
  const record = asRecord(value, "change impact meta");
  return {
    max_changed_files: asNumber(record.max_changed_files, "max changed files"),
    returned_changed_files: asNumber(record.returned_changed_files, "returned changed files"),
    max_symbols_per_file: asNumber(record.max_symbols_per_file, "max symbols per file"),
    returned_symbols: asNumber(record.returned_symbols, "returned symbols"),
    max_depth: asNumber(record.max_depth, "max depth"),
    max_nodes: asNumber(record.max_nodes, "max nodes"),
    max_edges: asNumber(record.max_edges, "max edges"),
    returned_nodes: asNumber(record.returned_nodes, "returned nodes"),
    max_chains: asNumber(record.max_chains, "max chains"),
    returned_chains: asNumber(record.returned_chains, "returned chains"),
    max_tests: asNumber(record.max_tests, "max tests"),
    returned_tests: asNumber(record.returned_tests, "returned tests"),
    changed_truncated: asBoolean(record.changed_truncated, "changed truncation"),
    symbols_truncated: asBoolean(record.symbols_truncated, "symbol truncation"),
    seeds_truncated: asBoolean(record.seeds_truncated, "seed truncation"),
    impact_truncated: asBoolean(record.impact_truncated, "impact truncation"),
    tests_truncated: asBoolean(record.tests_truncated, "test truncation"),
    truncated: asBoolean(record.truncated, "meta truncation"),
    warnings: asStringArray(record.warnings, "meta warnings"),
    suggestion: asNullableString(record.suggestion, "meta suggestion"),
  };
}

export async function fetchChangeImpact(
  repoId: number,
  options: {
    depth?: number;
    maxNodes?: number;
    maxEdges?: number;
    maxChangedFiles?: number;
  } = {},
): Promise<ChangeImpactReport> {
  const params = new URLSearchParams({
    depth: String(options.depth ?? 5),
    max_nodes: String(options.maxNodes ?? 300),
    max_edges: String(options.maxEdges ?? 800),
    max_changed_files: String(options.maxChangedFiles ?? 200),
  });
  const payload = asRecord(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/change-impact?${params.toString()}`,
      { timeoutMs: CHANGE_IMPACT_TIMEOUT_MS },
    ),
    "change impact report",
  );
  const git = asRecord(payload.git, "change impact git metadata");
  return {
    repo_id: asNumber(payload.repo_id, "change impact repository id"),
    generation: asNumber(payload.generation, "change impact generation"),
    git: {
      branch: asNullableString(git.branch, "git branch"),
      head: asNullableString(git.head, "git head"),
      head_short: asNullableString(git.head_short, "git short head"),
      detached: asBoolean(git.detached, "git detached flag"),
      empty_repo: asBoolean(git.empty_repo, "git empty flag"),
      base_revision: asNullableString(git.base_revision, "git base revision"),
    },
    freshness: parseFreshness(payload.freshness),
    changed_files: asArray(payload.changed_files, "changed files").map(parseChangedFile),
    direct_dependents: asArray(payload.direct_dependents, "direct dependents").map(
      parseImpactNodeWithEvidence,
    ),
    indirect_dependents: asArray(payload.indirect_dependents, "indirect dependents").map(
      parseImpactNodeWithEvidence,
    ),
    dependency_chains: asArray(payload.dependency_chains, "dependency chains").map(parseChain),
    suggested_tests: asArray(payload.suggested_tests, "suggested tests").map(parseSuggestedTest),
    cycle_groups: asArray(payload.cycle_groups, "cycle groups").map((group) =>
      asStringArray(group, "cycle group"),
    ),
    summary: parseSummary(payload.summary),
    limitations: asStringArray(payload.limitations, "change impact limitations"),
    meta: parseMeta(payload.meta),
  };
}
