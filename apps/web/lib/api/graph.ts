/**
 * Graph API client. Every field is validated before rendering.
 * Only resolved local imports are returned as edges; unresolved/external/
 * ambiguous declarations appear as counters and declaration lists.
 */

import { ApiError, apiFetch } from "@/lib/api/client";

export interface GraphImportDeclaration {
  module: string;
  imported_name: string | null;
  alias: string | null;
  import_type: string | null;
  kind: string;
  is_type_only: boolean;
  line: number;
  status: string;
  confidence: string;
  resolution: string;
  reason: string | null;
}

export interface GraphNode {
  id: number;
  name: string;
  path: string;
  dir_path: string;
  extension: string;
  language: string | null;
  symbol_count: number;
  import_count: number;
  parse_status: string;
  size_bytes: number;
  external_imports: number;
  unresolved_imports: number;
  ambiguous_imports: number;
  in_degree: number;
  out_degree: number;
  is_isolated: boolean;
}

export interface GraphEdge {
  id: string;
  source: number;
  target: number;
  source_path: string;
  target_path: string;
  import_count: number;
  verified_count: number;
  confidence: string;
  status: string;
  imports: GraphImportDeclaration[];
}

export interface GraphFilters {
  directory: string;
  language: string | null;
  extension: string | null;
  query: string | null;
  include_isolated: boolean;
}

export interface GraphMeta {
  total_nodes: number;
  total_edges: number;
  returned_nodes: number;
  returned_edges: number;
  omitted_nodes: number;
  omitted_edges: number;
  limited: boolean;
  node_limit: number;
  edge_limit: number;
  filters: GraphFilters;
  suggestion: string | null;
}

export interface TopFile {
  id: number;
  name: string;
  path: string;
  count: number;
}

export interface GraphStatistics {
  files: number;
  resolved_pairs: number;
  resolved_imports: number;
  isolated_files: number;
  weak_components: number;
  largest_component: number;
  external_imports: number;
  unresolved_imports: number;
  ambiguous_imports: number;
  parse_error_files: number;
  languages: Record<string, number>;
  directories: Record<string, number>;
  top_inbound: TopFile[];
  top_outbound: TopFile[];
}

export interface GraphOverview {
  repo_id: number;
  generation: number;
  nodes: GraphNode[];
  edges: GraphEdge[];
  statistics: GraphStatistics;
  meta: GraphMeta;
}

export interface GraphRelationship {
  node: GraphNode;
  import_count: number;
  imports: GraphImportDeclaration[];
}

export interface GraphNodeDetails extends GraphNode {
  incoming: GraphRelationship[];
  outgoing: GraphRelationship[];
  incoming_files: string[];
  outgoing_files: string[];
  non_resolved: GraphImportDeclaration[];
}

export interface GraphNeighborhood {
  repo_id: number;
  generation: number;
  seed: GraphNode;
  depth: number;
  direction: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  meta: {
    total_reachable: number;
    returned_nodes: number;
    returned_edges: number;
    omitted_nodes: number;
    omitted_edges: number;
    limited: boolean;
    node_limit: number;
    edge_limit: number;
    depth: number;
    direction: string;
    suggestion: string | null;
  };
}

export interface GraphQuery {
  directory?: string;
  language?: string;
  extension?: string;
  q?: string;
  includeIsolated?: boolean;
  maxNodes?: number;
  maxEdges?: number;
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

function asNumberMap(value: unknown, what: string): Record<string, number> {
  const record = asRecord(value, what);
  const result: Record<string, number> = {};
  for (const [key, item] of Object.entries(record)) {
    result[key] = asNumber(item, what);
  }
  return result;
}

export function parseDeclaration(value: unknown): GraphImportDeclaration {
  const record = asRecord(value, "import declaration");
  return {
    module: asString(record.module, "import module"),
    imported_name: asNullableString(record.imported_name, "imported name"),
    alias: asNullableString(record.alias, "import alias"),
    import_type: asNullableString(record.import_type, "import type"),
    kind: asString(record.kind, "import kind"),
    is_type_only: asBoolean(record.is_type_only, "type-only flag"),
    line: asNumber(record.line, "import line"),
    status: asString(record.status, "import status"),
    confidence: asString(record.confidence, "import confidence"),
    resolution: asString(record.resolution, "import resolution"),
    reason: asNullableString(record.reason, "import reason"),
  };
}

export function parseNode(value: unknown): GraphNode {
  const record = asRecord(value, "graph node");
  return {
    id: asNumber(record.id, "node id"),
    name: asString(record.name, "node name"),
    path: asString(record.path, "node path"),
    dir_path: asString(record.dir_path, "node directory"),
    extension: asString(record.extension, "node extension"),
    language: asNullableString(record.language, "node language"),
    symbol_count: asNumber(record.symbol_count, "symbol count"),
    import_count: asNumber(record.import_count, "import count"),
    parse_status: asString(record.parse_status, "parse status"),
    size_bytes: asNumber(record.size_bytes, "file size"),
    external_imports: asNumber(record.external_imports, "external imports"),
    unresolved_imports: asNumber(record.unresolved_imports, "unresolved imports"),
    ambiguous_imports: asNumber(record.ambiguous_imports, "ambiguous imports"),
    in_degree: asNumber(record.in_degree, "in degree"),
    out_degree: asNumber(record.out_degree, "out degree"),
    is_isolated: asBoolean(record.is_isolated, "isolated flag"),
  };
}

export function parseEdge(value: unknown): GraphEdge {
  const record = asRecord(value, "graph edge");
  return {
    id: asString(record.id, "edge id"),
    source: asNumber(record.source, "edge source"),
    target: asNumber(record.target, "edge target"),
    source_path: asString(record.source_path, "edge source path"),
    target_path: asString(record.target_path, "edge target path"),
    import_count: asNumber(record.import_count, "edge import count"),
    verified_count: asNumber(record.verified_count, "edge verified count"),
    confidence: asString(record.confidence, "edge confidence"),
    status: asString(record.status, "edge status"),
    imports: asArray(record.imports, "edge imports").map(parseDeclaration),
  };
}

function parseFilters(value: unknown): GraphFilters {
  const record = asRecord(value, "graph filters");
  return {
    directory: asString(record.directory, "filter directory"),
    language: asNullableString(record.language, "filter language"),
    extension: asNullableString(record.extension, "filter extension"),
    query: asNullableString(record.query, "filter query"),
    include_isolated: asBoolean(record.include_isolated, "include isolated"),
  };
}

function parseMeta(value: unknown): GraphMeta {
  const record = asRecord(value, "graph meta");
  return {
    total_nodes: asNumber(record.total_nodes, "total nodes"),
    total_edges: asNumber(record.total_edges, "total edges"),
    returned_nodes: asNumber(record.returned_nodes, "returned nodes"),
    returned_edges: asNumber(record.returned_edges, "returned edges"),
    omitted_nodes: asNumber(record.omitted_nodes, "omitted nodes"),
    omitted_edges: asNumber(record.omitted_edges, "omitted edges"),
    limited: asBoolean(record.limited, "limited flag"),
    node_limit: asNumber(record.node_limit, "node limit"),
    edge_limit: asNumber(record.edge_limit, "edge limit"),
    filters: parseFilters(record.filters),
    suggestion: asNullableString(record.suggestion, "limit suggestion"),
  };
}

function parseTop(value: unknown): TopFile {
  const record = asRecord(value, "top file");
  return {
    id: asNumber(record.id, "top file id"),
    name: asString(record.name, "top file name"),
    path: asString(record.path, "top file path"),
    count: asNumber(record.count, "top file count"),
  };
}

function parseStatistics(value: unknown): GraphStatistics {
  const record = asRecord(value, "graph statistics");
  return {
    files: asNumber(record.files, "file count"),
    resolved_pairs: asNumber(record.resolved_pairs, "resolved pairs"),
    resolved_imports: asNumber(record.resolved_imports, "resolved imports"),
    isolated_files: asNumber(record.isolated_files, "isolated files"),
    weak_components: asNumber(record.weak_components, "components"),
    largest_component: asNumber(record.largest_component, "largest component"),
    external_imports: asNumber(record.external_imports, "external imports"),
    unresolved_imports: asNumber(record.unresolved_imports, "unresolved imports"),
    ambiguous_imports: asNumber(record.ambiguous_imports, "ambiguous imports"),
    parse_error_files: asNumber(record.parse_error_files, "parse error files"),
    languages: asNumberMap(record.languages, "languages"),
    directories: asNumberMap(record.directories, "directories"),
    top_inbound: asArray(record.top_inbound, "top inbound").map(parseTop),
    top_outbound: asArray(record.top_outbound, "top outbound").map(parseTop),
  };
}

function buildQuery(query: GraphQuery): string {
  const params = new URLSearchParams();
  if (query.directory) {
    params.set("directory", query.directory);
  }
  if (query.language) {
    params.set("language", query.language);
  }
  if (query.extension) {
    params.set("ext", query.extension);
  }
  if (query.q) {
    params.set("q", query.q);
  }
  if (query.includeIsolated !== undefined) {
    params.set("include_isolated", String(query.includeIsolated));
  }
  if (query.maxNodes !== undefined) {
    params.set("max_nodes", String(query.maxNodes));
  }
  if (query.maxEdges !== undefined) {
    params.set("max_edges", String(query.maxEdges));
  }
  const suffix = params.toString();
  return suffix ? `?${suffix}` : "";
}

export async function fetchGraph(repoId: number, query: GraphQuery = {}): Promise<GraphOverview> {
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/graph${buildQuery(query)}`),
    "graph",
  );
  return {
    repo_id: asNumber(payload.repo_id, "graph repository id"),
    generation: asNumber(payload.generation, "graph generation"),
    nodes: asArray(payload.nodes, "graph nodes").map(parseNode),
    edges: asArray(payload.edges, "graph edges").map(parseEdge),
    statistics: parseStatistics(payload.statistics),
    meta: parseMeta(payload.meta),
  };
}

export async function fetchGraphStatistics(repoId: number): Promise<GraphStatistics> {
  return parseStatistics(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/graph/statistics`),
  );
}

export async function fetchGraphNode(
  repoId: number,
  fileId: number,
  options: { generation?: number | null } = {},
): Promise<GraphNodeDetails> {
  const query = new URLSearchParams();
  if (options.generation !== undefined && options.generation !== null) {
    query.set("generation", String(options.generation));
  }
  const suffix = query.toString() ? `?${query.toString()}` : "";
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/graph/nodes/${fileId}${suffix}`),
    "graph node details",
  );
  const node = asRecord(payload.node, "graph node");
  const base = parseNode(node);
  return {
    ...base,
    incoming: asArray(node.incoming, "incoming edges").map((value) => {
      const record = asRecord(value, "incoming relationship");
      return {
        node: parseNode(record.node),
        import_count: asNumber(record.import_count, "relationship import count"),
        imports: asArray(record.imports, "relationship imports").map(parseDeclaration),
      };
    }),
    outgoing: asArray(node.outgoing, "outgoing edges").map((value) => {
      const record = asRecord(value, "outgoing relationship");
      return {
        node: parseNode(record.node),
        import_count: asNumber(record.import_count, "relationship import count"),
        imports: asArray(record.imports, "relationship imports").map(parseDeclaration),
      };
    }),
    incoming_files: asArray(node.incoming_files, "incoming files").map((item) =>
      asString(item, "incoming file"),
    ),
    outgoing_files: asArray(node.outgoing_files, "outgoing files").map((item) =>
      asString(item, "outgoing file"),
    ),
    non_resolved: asArray(node.non_resolved, "non-resolved imports").map(parseDeclaration),
  };
}

export async function searchGraphNodes(
  repoId: number,
  query: string,
  limit = 20,
): Promise<GraphNode[]> {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/graph/search?${params.toString()}`),
    "graph search",
  );
  return asArray(payload.nodes, "graph search nodes").map(parseNode);
}

export async function fetchNeighborhood(
  repoId: number,
  fileId: number,
  options: {
    depth?: number;
    direction?: "both" | "inbound" | "outbound";
    maxNodes?: number;
    maxEdges?: number;
    generation?: number | null;
  } = {},
): Promise<GraphNeighborhood> {
  const params = new URLSearchParams({
    file_id: String(fileId),
    depth: String(options.depth ?? 1),
    direction: options.direction ?? "both",
  });
  if (options.generation !== undefined && options.generation !== null) {
    params.set("generation", String(options.generation));
  }
  if (options.maxNodes !== undefined) {
    params.set("max_nodes", String(options.maxNodes));
  }
  if (options.maxEdges !== undefined) {
    params.set("max_edges", String(options.maxEdges));
  }

  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/graph/neighborhood?${params.toString()}`),
    "graph neighborhood",
  );
  const meta = asRecord(payload.meta, "neighborhood meta");
  return {
    repo_id: asNumber(payload.repo_id, "neighborhood repository id"),
    generation: asNumber(payload.generation, "neighborhood generation"),
    seed: parseNode(payload.seed),
    depth: asNumber(payload.depth, "neighborhood depth"),
    direction: asString(payload.direction, "neighborhood direction"),
    nodes: asArray(payload.nodes, "neighborhood nodes").map(parseNode),
    edges: asArray(payload.edges, "neighborhood edges").map(parseEdge),
    meta: {
      total_reachable: asNumber(meta.total_reachable, "total reachable"),
      returned_nodes: asNumber(meta.returned_nodes, "returned nodes"),
      returned_edges: asNumber(meta.returned_edges, "returned edges"),
      omitted_nodes: asNumber(meta.omitted_nodes, "omitted nodes"),
      omitted_edges: asNumber(meta.omitted_edges, "omitted edges"),
      limited: asBoolean(meta.limited, "limited flag"),
      node_limit: asNumber(meta.node_limit, "node limit"),
      edge_limit: asNumber(meta.edge_limit, "edge limit"),
      depth: asNumber(meta.depth, "meta depth"),
      direction: asString(meta.direction, "meta direction"),
      suggestion: asNullableString(meta.suggestion, "limit suggestion"),
    },
  };
}
