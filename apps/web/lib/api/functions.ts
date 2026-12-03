/**
 * Function-level call graph API client with runtime validation.
 */

import { ApiError, apiFetch } from "@/lib/api/client";

export interface FunctionItem {
  id: number;
  repo_id: number;
  file_id: number;
  file_path: string;
  name: string;
  qualname: string;
  kind: string;
  start_line: number;
  end_line: number;
  signature: string | null;
  is_exported: boolean;
  visibility: string | null;
  language: string | null;
  outgoing_calls: number;
  incoming_calls: number;
  unresolved_calls: number;
}

export interface FunctionFile {
  dir_path: string;
  extension: string;
  size_bytes: number;
  parse_status: string;
  line_count: number;
}

export interface FunctionList {
  repo_id: number;
  generation: number;
  total: number;
  limit: number;
  offset: number;
  functions: FunctionItem[];
}

export interface FunctionDetail {
  repo_id: number;
  generation: number;
  function: FunctionItem;
  file: FunctionFile | null;
}

export interface FunctionGraphNode extends FunctionItem {
  depth: number;
}

export interface FunctionGraphEdge {
  id: number;
  source_symbol_id: number;
  target_symbol_id: number;
  source_qualname: string;
  target_qualname: string;
  source_name: string;
  target_name: string;
  source_path: string;
  target_path: string;
  line: number;
  col: number;
  callee: string;
  status: string;
  confidence: string;
  resolution: string;
  reason: string | null;
}

export interface UnresolvedCall {
  id: number;
  source_symbol_id: number;
  source_qualname: string;
  source_path: string;
  callee: string;
  callee_name: string | null;
  line: number;
  col: number;
  status: string;
  confidence: string;
  resolution: string;
  reason: string | null;
}

export interface FunctionGraphMeta {
  returned_nodes: number;
  returned_edges: number;
  omitted_nodes: number;
  omitted_edges: number;
  node_limit: number;
  edge_limit: number;
  depth: number;
  direction: string;
  limited: boolean;
  suggestion: string | null;
}

export interface FunctionGraph {
  repo_id: number;
  generation: number;
  seed_symbol_id: number;
  depth: number;
  direction: string;
  nodes: FunctionGraphNode[];
  edges: FunctionGraphEdge[];
  unresolved_calls: UnresolvedCall[];
  meta: FunctionGraphMeta;
}

export interface CallSite {
  line: number;
  col: number;
  callee: string;
  confidence: string;
  resolution: string;
}

export interface ImpactFunction extends FunctionItem {
  depth: number;
  direct: boolean;
  dependency_chain: string[];
  call_site: CallSite | null;
  explanation: string;
  relationship: "direct_caller" | "transitive_caller";
}

export interface FunctionImpact {
  repo_id: number;
  generation: number;
  seed: FunctionItem;
  depth: number;
  summary: {
    direct_count: number;
    transitive_count: number;
    affected_count: number;
    affected_total: number;
    affected_files: number;
    max_depth_reached: number;
    truncated: boolean;
  };
  affected_functions: ImpactFunction[];
  affected_files: string[];
  limitations: string[];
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

function asNullableString(value: unknown, what: string): string | null {
  return value === null ? null : asString(value, what);
}

function asArray(value: unknown, what: string): unknown[] {
  if (!Array.isArray(value)) {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function parseFunction(value: unknown): FunctionItem {
  const record = asRecord(value, "function");
  return {
    id: asNumber(record.id, "function id"),
    repo_id: asNumber(record.repo_id, "function repository id"),
    file_id: asNumber(record.file_id, "function file id"),
    file_path: asString(record.file_path, "function file path"),
    name: asString(record.name, "function name"),
    qualname: asString(record.qualname, "function qualname"),
    kind: asString(record.kind, "function kind"),
    start_line: asNumber(record.start_line, "function start line"),
    end_line: asNumber(record.end_line, "function end line"),
    signature: asNullableString(record.signature, "function signature"),
    is_exported: asBoolean(record.is_exported, "function exported flag"),
    visibility: asNullableString(record.visibility, "function visibility"),
    language: asNullableString(record.language, "function language"),
    outgoing_calls: asNumber(record.outgoing_calls, "outgoing call count"),
    incoming_calls: asNumber(record.incoming_calls, "incoming call count"),
    unresolved_calls: asNumber(record.unresolved_calls, "unresolved call count"),
  };
}

function parseGraphEdge(value: unknown): FunctionGraphEdge {
  const record = asRecord(value, "call edge");
  return {
    id: asNumber(record.id, "call edge id"),
    source_symbol_id: asNumber(record.source_symbol_id, "caller id"),
    target_symbol_id: asNumber(record.target_symbol_id, "callee id"),
    source_qualname: asString(record.source_qualname, "caller qualname"),
    target_qualname: asString(record.target_qualname, "callee qualname"),
    source_name: asString(record.source_name, "caller name"),
    target_name: asString(record.target_name, "callee name"),
    source_path: asString(record.source_path, "caller path"),
    target_path: asString(record.target_path, "callee path"),
    line: asNumber(record.line, "call line"),
    col: asNumber(record.col, "call column"),
    callee: asString(record.callee, "call target"),
    status: asString(record.status, "call status"),
    confidence: asString(record.confidence, "call confidence"),
    resolution: asString(record.resolution, "call resolution"),
    reason: asNullableString(record.reason, "call reason"),
  };
}

function parseUnresolvedCall(value: unknown): UnresolvedCall {
  const record = asRecord(value, "unresolved call");
  return {
    id: asNumber(record.id, "unresolved call id"),
    source_symbol_id: asNumber(record.source_symbol_id, "unresolved caller id"),
    source_qualname: asString(record.source_qualname, "unresolved caller qualname"),
    source_path: asString(record.source_path, "unresolved caller path"),
    callee: asString(record.callee, "unresolved callee"),
    callee_name: asNullableString(record.callee_name, "unresolved callee name"),
    line: asNumber(record.line, "unresolved call line"),
    col: asNumber(record.col, "unresolved call column"),
    status: asString(record.status, "unresolved call status"),
    confidence: asString(record.confidence, "unresolved call confidence"),
    resolution: asString(record.resolution, "unresolved call resolution"),
    reason: asNullableString(record.reason, "unresolved call reason"),
  };
}

export async function listFunctions(
  repoId: number,
  options: { q?: string; path?: string; limit?: number; offset?: number } = {},
): Promise<FunctionList> {
  const params = new URLSearchParams();
  if (options.q) params.set("q", options.q);
  if (options.path) params.set("path", options.path);
  params.set("limit", String(options.limit ?? 50));
  params.set("offset", String(options.offset ?? 0));
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/functions?${params.toString()}`),
    "function list",
  );
  return {
    repo_id: asNumber(record.repo_id, "function list repository id"),
    generation: asNumber(record.generation, "function list generation"),
    total: asNumber(record.total, "function total"),
    limit: asNumber(record.limit, "function limit"),
    offset: asNumber(record.offset, "function offset"),
    functions: asArray(record.functions, "functions").map(parseFunction),
  };
}

export async function getFunction(
  repoId: number,
  symbolId: number,
  generation?: number,
): Promise<FunctionDetail> {
  const params = new URLSearchParams();
  if (generation !== undefined) params.set("generation", String(generation));
  const suffix = params.size > 0 ? `?${params.toString()}` : "";
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/functions/${symbolId}${suffix}`),
    "function detail",
  );
  const fileRecord = record.file === null ? null : asRecord(record.file, "function file");
  return {
    repo_id: asNumber(record.repo_id, "function detail repository id"),
    generation: asNumber(record.generation, "function detail generation"),
    function: parseFunction(record.function),
    file: fileRecord
      ? {
          dir_path: asString(fileRecord.dir_path, "file directory"),
          extension: asString(fileRecord.extension, "file extension"),
          size_bytes: asNumber(fileRecord.size_bytes, "file size"),
          parse_status: asString(fileRecord.parse_status, "file parse status"),
          line_count: asNumber(fileRecord.line_count, "file line count"),
        }
      : null,
  };
}

export async function getFunctionGraph(
  repoId: number,
  symbolId: number,
  options: {
    depth?: number;
    direction?: "both" | "incoming" | "outgoing";
    maxNodes?: number;
    maxEdges?: number;
    generation?: number;
  } = {},
): Promise<FunctionGraph> {
  const params = new URLSearchParams();
  params.set("depth", String(options.depth ?? 1));
  params.set("direction", options.direction ?? "both");
  params.set("max_nodes", String(options.maxNodes ?? 100));
  params.set("max_edges", String(options.maxEdges ?? 300));
  if (options.generation !== undefined) params.set("generation", String(options.generation));
  const record = asRecord(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/functions/${symbolId}/graph?${params.toString()}`,
    ),
    "function graph",
  );
  const meta = asRecord(record.meta, "function graph meta");
  return {
    repo_id: asNumber(record.repo_id, "graph repository id"),
    generation: asNumber(record.generation, "graph generation"),
    seed_symbol_id: asNumber(record.seed_symbol_id, "graph seed id"),
    depth: asNumber(record.depth, "graph depth"),
    direction: asString(record.direction, "graph direction"),
    nodes: asArray(record.nodes, "graph nodes").map((value) => {
      const node = parseFunction(value);
      const nodeRecord = asRecord(value, "graph node");
      return { ...node, depth: asNumber(nodeRecord.depth, "graph node depth") };
    }),
    edges: asArray(record.edges, "graph edges").map(parseGraphEdge),
    unresolved_calls: asArray(record.unresolved_calls, "unresolved calls").map(
      parseUnresolvedCall,
    ),
    meta: {
      returned_nodes: asNumber(meta.returned_nodes, "returned nodes"),
      returned_edges: asNumber(meta.returned_edges, "returned edges"),
      omitted_nodes: asNumber(meta.omitted_nodes, "omitted nodes"),
      omitted_edges: asNumber(meta.omitted_edges, "omitted edges"),
      node_limit: asNumber(meta.node_limit, "node limit"),
      edge_limit: asNumber(meta.edge_limit, "edge limit"),
      depth: asNumber(meta.depth, "graph meta depth"),
      direction: asString(meta.direction, "graph meta direction"),
      limited: asBoolean(meta.limited, "graph limited flag"),
      suggestion: asNullableString(meta.suggestion, "graph suggestion"),
    },
  };
}

export async function getFunctionImpact(
  repoId: number,
  symbolId: number,
  options: { depth?: number; maxNodes?: number; generation?: number } = {},
): Promise<FunctionImpact> {
  const params = new URLSearchParams();
  params.set("depth", String(options.depth ?? 5));
  params.set("max_nodes", String(options.maxNodes ?? 200));
  if (options.generation !== undefined) params.set("generation", String(options.generation));
  const record = asRecord(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/functions/${symbolId}/impact?${params.toString()}`,
    ),
    "function impact",
  );
  const summary = asRecord(record.summary, "function impact summary");
  return {
    repo_id: asNumber(record.repo_id, "impact repository id"),
    generation: asNumber(record.generation, "impact generation"),
    seed: parseFunction(record.seed),
    depth: asNumber(record.depth, "impact depth"),
    summary: {
      direct_count: asNumber(summary.direct_count, "direct count"),
      transitive_count: asNumber(summary.transitive_count, "transitive count"),
      affected_count: asNumber(summary.affected_count, "affected count"),
      affected_total: asNumber(summary.affected_total, "affected total"),
      affected_files: asNumber(summary.affected_files, "affected files"),
      max_depth_reached: asNumber(summary.max_depth_reached, "max depth"),
      truncated: asBoolean(summary.truncated, "impact truncated flag"),
    },
    affected_functions: asArray(record.affected_functions, "affected functions").map(
      (value) => {
        const item = parseFunction(value);
        const itemRecord = asRecord(value, "affected function");
        const callSite =
          itemRecord.call_site === null
            ? null
            : asRecord(itemRecord.call_site, "impact call site");
        return {
          ...item,
          depth: asNumber(itemRecord.depth, "impact depth"),
          direct: asBoolean(itemRecord.direct, "impact direct flag"),
          dependency_chain: asArray(
            itemRecord.dependency_chain,
            "dependency chain",
          ).map((entry) => asString(entry, "dependency chain entry")),
          call_site: callSite
            ? {
                line: asNumber(callSite.line, "call site line"),
                col: asNumber(callSite.col, "call site column"),
                callee: asString(callSite.callee, "call site callee"),
                confidence: asString(callSite.confidence, "call site confidence"),
                resolution: asString(callSite.resolution, "call site resolution"),
              }
            : null,
          explanation: asString(itemRecord.explanation, "impact explanation"),
          relationship: asString(
            itemRecord.relationship,
            "impact relationship",
          ) as ImpactFunction["relationship"],
        };
      },
    ),
    affected_files: asArray(record.affected_files, "affected files").map((entry) =>
      asString(entry, "affected file"),
    ),
    limitations: asArray(record.limitations, "impact limitations").map((entry) =>
      asString(entry, "impact limitation"),
    ),
  };
}
