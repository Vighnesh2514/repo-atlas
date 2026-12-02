/**
 * Transitive impact API client.
 *
 * The backend returns only repository-relative paths and resolved local
 * dependency data. Every field is validated before it reaches the UI.
 */

import { ApiError, apiFetch } from "@/lib/api/client";
import {
  parseDeclaration,
  parseEdge,
  parseNode,
  type GraphEdge,
  type GraphImportDeclaration,
  type GraphNode,
} from "@/lib/api/graph";

export type ImpactRelationship =
  | "selected_file"
  | "direct_symbol_name_import"
  | "direct_symbol_name_ambiguous"
  | "direct_file_import"
  | "indirect_file_import";

export type ImpactEdgeRole = "propagation" | "context";

export interface ImpactEdge extends GraphEdge {
  impact_role: ImpactEdgeRole;
}

export interface ImpactSymbol {
  id: number;
  repo_id: number;
  file_id: number;
  name: string;
  qualname: string;
  kind: string;
  start_line: number;
  end_line: number;
  signature: string | null;
  is_exported: boolean;
  visibility: string | null;
}

export interface ImpactNode extends GraphNode {
  depth: number;
  direct: boolean;
  is_test: boolean;
  score: number;
  score_factors: string[];
  dependency_chain: string[];
  dependency_target: string | null;
  dependency_imports: GraphImportDeclaration[];
  imported_names: string[];
  symbol_match: boolean;
  symbol_match_ambiguous: boolean;
  symbol_match_reason: string | null;
  relationship: ImpactRelationship;
  test_reasons: string[];
  in_cycle: boolean;
}

export interface ImpactSummary {
  direct_count: number;
  indirect_count: number;
  affected_count: number;
  affected_total: number;
  direct_available: number;
  test_count: number;
  symbol_related_count: number;
  ambiguous_symbol_match_count: number;
  max_depth_reached: number;
  cycle_detected: boolean;
  truncated: boolean;
  partial: boolean;
  ranking_note: string;
}

export interface ImpactMeta {
  depth: number;
  max_depth: number;
  max_nodes: number;
  max_edges: number;
  returned_nodes: number;
  discovered_nodes: number;
  returned_edges: number;
  direct_available: number;
  limited: boolean;
  truncated_nodes: boolean;
  truncated_edges: boolean;
  discovery_truncated: boolean;
  suggestion: string | null;
}

export interface ImpactReport {
  repo_id: number;
  generation: number;
  path: string;
  seed: ImpactNode;
  symbols: ImpactSymbol[];
  symbols_total: number;
  selected_symbol: ImpactSymbol | null;
  selected_symbol_ambiguous: boolean;
  selected_symbol_duplicate_count: number;
  summary: ImpactSummary;
  direct_dependents: ImpactNode[];
  indirect_dependents: ImpactNode[];
  test_candidates: ImpactNode[];
  nodes: ImpactNode[];
  edges: ImpactEdge[];
  cycle_groups: string[][];
  limitations: string[];
  meta: ImpactMeta;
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

function parseImpactSymbol(value: unknown): ImpactSymbol {
  const record = asRecord(value, "impact symbol");
  return {
    id: asNumber(record.id, "symbol id"),
    repo_id: asNumber(record.repo_id, "symbol repository id"),
    file_id: asNumber(record.file_id, "symbol file id"),
    name: asString(record.name, "symbol name"),
    qualname: asString(record.qualname, "symbol qualified name"),
    kind: asString(record.kind, "symbol kind"),
    start_line: asNumber(record.start_line, "symbol start line"),
    end_line: asNumber(record.end_line, "symbol end line"),
    signature: asNullableString(record.signature, "symbol signature"),
    is_exported: asBoolean(record.is_exported, "symbol export flag"),
    visibility: asNullableString(record.visibility, "symbol visibility"),
  };
}

export function parseImpactNode(value: unknown): ImpactNode {
  const record = asRecord(value, "impact node");
  const relationship = asString(record.relationship, "impact relationship");
  if (
    relationship !== "selected_file" &&
    relationship !== "direct_symbol_name_import" &&
    relationship !== "direct_symbol_name_ambiguous" &&
    relationship !== "direct_file_import" &&
    relationship !== "indirect_file_import"
  ) {
    throw new ApiError("The API returned an invalid impact relationship.");
  }
  return {
    ...parseNode(value),
    depth: asNumber(record.depth, "impact depth"),
    direct: asBoolean(record.direct, "impact direct flag"),
    is_test: asBoolean(record.is_test, "impact test flag"),
    score: asNumber(record.score, "impact score"),
    score_factors: asStringArray(record.score_factors, "impact score factors"),
    dependency_chain: asStringArray(record.dependency_chain, "impact dependency chain"),
    dependency_target: asNullableString(record.dependency_target, "impact dependency target"),
    dependency_imports: asArray(record.dependency_imports, "impact dependency imports").map(
      parseDeclaration,
    ),
    imported_names: asStringArray(record.imported_names, "impact imported names"),
    symbol_match: asBoolean(record.symbol_match, "impact symbol match"),
    symbol_match_ambiguous: asBoolean(
      record.symbol_match_ambiguous,
      "impact symbol ambiguity",
    ),
    symbol_match_reason: asNullableString(
      record.symbol_match_reason,
      "impact symbol match reason",
    ),
    relationship,
    test_reasons: asStringArray(record.test_reasons, "impact test reasons"),
    in_cycle: asBoolean(record.in_cycle, "impact cycle flag"),
  };
}

function parseImpactEdge(value: unknown): ImpactEdge {
  const record = asRecord(value, "impact edge");
  const role = asString(record.impact_role, "impact edge role");
  if (role !== "propagation" && role !== "context") {
    throw new ApiError("The API returned an invalid impact edge role.");
  }
  return {
    ...parseEdge(value),
    impact_role: role,
  };
}

function parseSummary(value: unknown): ImpactSummary {
  const record = asRecord(value, "impact summary");
  return {
    direct_count: asNumber(record.direct_count, "direct count"),
    indirect_count: asNumber(record.indirect_count, "indirect count"),
    affected_count: asNumber(record.affected_count, "affected count"),
    affected_total: asNumber(record.affected_total, "affected total"),
    direct_available: asNumber(record.direct_available, "direct available"),
    test_count: asNumber(record.test_count, "test count"),
    symbol_related_count: asNumber(record.symbol_related_count, "symbol related count"),
    ambiguous_symbol_match_count: asNumber(
      record.ambiguous_symbol_match_count,
      "ambiguous symbol match count",
    ),
    max_depth_reached: asNumber(record.max_depth_reached, "max depth reached"),
    cycle_detected: asBoolean(record.cycle_detected, "cycle detected"),
    truncated: asBoolean(record.truncated, "truncated"),
    partial: asBoolean(record.partial, "partial"),
    ranking_note: asString(record.ranking_note, "ranking note"),
  };
}

function parseMeta(value: unknown): ImpactMeta {
  const record = asRecord(value, "impact meta");
  return {
    depth: asNumber(record.depth, "impact depth"),
    max_depth: asNumber(record.max_depth, "impact max depth"),
    max_nodes: asNumber(record.max_nodes, "impact max nodes"),
    max_edges: asNumber(record.max_edges, "impact max edges"),
    returned_nodes: asNumber(record.returned_nodes, "impact returned nodes"),
    discovered_nodes: asNumber(record.discovered_nodes, "impact discovered nodes"),
    returned_edges: asNumber(record.returned_edges, "impact returned edges"),
    direct_available: asNumber(record.direct_available, "impact direct available"),
    limited: asBoolean(record.limited, "impact limited"),
    truncated_nodes: asBoolean(record.truncated_nodes, "impact truncated nodes"),
    truncated_edges: asBoolean(record.truncated_edges, "impact truncated edges"),
    discovery_truncated: asBoolean(
      record.discovery_truncated,
      "impact discovery truncated",
    ),
    suggestion: asNullableString(record.suggestion, "impact suggestion"),
  };
}

export async function fetchImpact(
  repoId: number,
  path: string,
  options: {
    symbolId?: number | null;
    generation?: number | null;
    depth?: number;
    maxNodes?: number;
    maxEdges?: number;
  } = {},
): Promise<ImpactReport> {
  const params = new URLSearchParams({
    path,
    depth: String(options.depth ?? 5),
    max_nodes: String(options.maxNodes ?? 200),
    max_edges: String(options.maxEdges ?? 600),
  });
  if (options.symbolId !== undefined && options.symbolId !== null) {
    params.set("symbol_id", String(options.symbolId));
  }
  if (options.generation !== undefined && options.generation !== null) {
    params.set("generation", String(options.generation));
  }

  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/impact?${params.toString()}`),
    "impact report",
  );
  const meta = parseMeta(payload.meta);
  return {
    repo_id: asNumber(payload.repo_id, "impact repository id"),
    generation: asNumber(payload.generation, "impact generation"),
    path: asString(payload.path, "impact path"),
    seed: parseImpactNode(payload.seed),
    symbols: asArray(payload.symbols, "impact symbols").map(parseImpactSymbol),
    symbols_total: asNumber(payload.symbols_total, "symbol total"),
    selected_symbol:
      payload.selected_symbol === null ? null : parseImpactSymbol(payload.selected_symbol),
    selected_symbol_ambiguous: asBoolean(
      payload.selected_symbol_ambiguous,
      "selected symbol ambiguity",
    ),
    selected_symbol_duplicate_count: asNumber(
      payload.selected_symbol_duplicate_count,
      "selected symbol duplicate count",
    ),
    summary: parseSummary(payload.summary),
    direct_dependents: asArray(payload.direct_dependents, "direct dependents").map(
      parseImpactNode,
    ),
    indirect_dependents: asArray(payload.indirect_dependents, "indirect dependents").map(
      parseImpactNode,
    ),
    test_candidates: asArray(payload.test_candidates, "test candidates").map(parseImpactNode),
    nodes: asArray(payload.nodes, "impact nodes").map(parseImpactNode),
    edges: asArray(payload.edges, "impact edges").map(parseImpactEdge),
    cycle_groups: asArray(payload.cycle_groups, "cycle groups").map((group) =>
      asStringArray(group, "cycle group"),
    ),
    limitations: asStringArray(payload.limitations, "impact limitations"),
    meta,
  };
}
