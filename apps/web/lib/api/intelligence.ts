/**
 * Code intelligence API client: symbols, imports, dependencies, statistics.
 * Every field is validated before it reaches the UI.
 */

import { ApiError, apiFetch } from "@/lib/api/client";
import { parseScanRun, type ScanRun } from "@/lib/api/repos";

export interface SymbolItem {
  id: number;
  repo_id: number;
  file_id: number;
  file_path: string;
  parent_id: number | null;
  name: string;
  qualname: string;
  kind: string;
  start_line: number;
  start_col: number;
  end_line: number;
  end_col: number;
  signature: string | null;
  is_exported: boolean;
  visibility: string | null;
  parameters: string[];
  language: string | null;
  doc: string | null;
}

export interface FileParseMeta {
  path: string;
  parse_status: string;
  parse_error: string | null;
  symbol_count: number;
  import_count: number;
}

export interface SymbolList {
  repo_id: number;
  file: FileParseMeta | null;
  total: number;
  symbols: SymbolItem[];
}

export interface ImportItem {
  id: number;
  module: string;
  imported_name: string | null;
  alias: string | null;
  import_type: string | null;
  is_type_only: boolean;
  kind: string;
  line: number;
  col: number;
  status: string;
  confidence: string;
  resolution: string;
  reason: string | null;
  path: string;
  target_path: string | null;
}

export interface ImportList {
  repo_id: number;
  path: string;
  total: number;
  imports: ImportItem[];
}

export interface DependencySummary {
  total: number;
  resolved: number;
  unresolved: number;
  external: number;
  ambiguous: number;
}

export interface DependencyList {
  repo_id: number;
  path: string;
  direction: string;
  summary: DependencySummary;
  dependencies: ImportItem[];
}

export interface IntelligenceStatistics {
  files_total: number;
  files_supported: number;
  files_parsed: number;
  files_failed: number;
  files_skipped: number;
  symbols: number;
  imports: number;
  dependencies: Record<string, number>;
  by_kind: Record<string, number>;
  by_language: Record<string, number>;
}

export interface ParseErrorItem {
  path: string;
  status: string;
  error: string | null;
}

export interface IntelligenceReport {
  repo_id: number;
  statistics: IntelligenceStatistics;
  parse_errors: ParseErrorItem[];
  run: ScanRun | null;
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

function asNullableNumber(value: unknown, what: string): number | null {
  return value === null ? null : asNumber(value, what);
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

function asNumberMap(value: unknown, what: string): Record<string, number> {
  const record = asRecord(value, what);
  const result: Record<string, number> = {};
  for (const [key, item] of Object.entries(record)) {
    result[key] = asNumber(item, what);
  }
  return result;
}

function parseSymbol(value: unknown): SymbolItem {
  const record = asRecord(value, "symbol");
  return {
    id: asNumber(record.id, "symbol id"),
    repo_id: asNumber(record.repo_id, "symbol repository id"),
    file_id: asNumber(record.file_id, "symbol file id"),
    file_path: asString(record.file_path, "symbol file path"),
    parent_id: asNullableNumber(record.parent_id, "parent symbol id"),
    name: asString(record.name, "symbol name"),
    qualname: asString(record.qualname, "symbol qualified name"),
    kind: asString(record.kind, "symbol kind"),
    start_line: asNumber(record.start_line, "symbol start line"),
    start_col: asNumber(record.start_col, "symbol start column"),
    end_line: asNumber(record.end_line, "symbol end line"),
    end_col: asNumber(record.end_col, "symbol end column"),
    signature: asNullableString(record.signature, "symbol signature"),
    is_exported: asBoolean(record.is_exported, "export flag"),
    visibility: asNullableString(record.visibility, "symbol visibility"),
    parameters: asStringArray(record.parameters, "symbol parameters"),
    language: asNullableString(record.language, "symbol language"),
    doc: asNullableString(record.doc, "symbol doc"),
  };
}

function parseFileMeta(value: unknown): FileParseMeta {
  const record = asRecord(value, "file parse metadata");
  return {
    path: asString(record.path, "file path"),
    parse_status: asString(record.parse_status, "parse status"),
    parse_error: asNullableString(record.parse_error, "parse error"),
    symbol_count: asNumber(record.symbol_count, "symbol count"),
    import_count: asNumber(record.import_count, "import count"),
  };
}

function parseImport(value: unknown): ImportItem {
  const record = asRecord(value, "import");
  return {
    id: asNumber(record.id, "import id"),
    module: asString(record.module, "import module"),
    imported_name: asNullableString(record.imported_name, "imported name"),
    alias: asNullableString(record.alias, "import alias"),
    import_type: asNullableString(record.import_type, "import type"),
    is_type_only: asBoolean(record.is_type_only, "type-only flag"),
    kind: asString(record.kind, "import kind"),
    line: asNumber(record.line, "import line"),
    col: asNumber(record.col, "import column"),
    status: asString(record.status, "import status"),
    confidence: asString(record.confidence, "import confidence"),
    resolution: asString(record.resolution, "import resolution"),
    reason: asNullableString(record.reason, "import reason"),
    path: asString(record.path, "import source path"),
    target_path: asNullableString(record.target_path, "import target path"),
  };
}

export async function listSymbols(
  repoId: number,
  options: { path?: string; q?: string; kind?: string; limit?: number } = {},
): Promise<SymbolList> {
  const params = new URLSearchParams();
  if (options.path) {
    params.set("path", options.path);
  }
  if (options.q) {
    params.set("q", options.q);
  }
  if (options.kind) {
    params.set("kind", options.kind);
  }
  if (options.limit) {
    params.set("limit", String(options.limit));
  }

  const suffix = params.toString();
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/symbols${suffix ? `?${suffix}` : ""}`),
    "symbol list",
  );
  return {
    repo_id: asNumber(payload.repo_id, "symbol repository id"),
    file: payload.file === null ? null : parseFileMeta(payload.file),
    total: asNumber(payload.total, "symbol total"),
    symbols: asArray(payload.symbols, "symbols").map(parseSymbol),
  };
}

export async function listImports(repoId: number, path: string): Promise<ImportList> {
  const params = new URLSearchParams({ path });
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/imports?${params.toString()}`),
    "imports",
  );
  return {
    repo_id: asNumber(payload.repo_id, "import repository id"),
    path: asString(payload.path, "import file path"),
    total: asNumber(payload.total, "import total"),
    imports: asArray(payload.imports, "imports").map(parseImport),
  };
}

export async function getDependencies(
  repoId: number,
  path: string,
  direction: "outbound" | "inbound" | "both" = "outbound",
): Promise<DependencyList> {
  const params = new URLSearchParams({ path, direction });
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/dependencies?${params.toString()}`),
    "dependencies",
  );
  const summary = asRecord(payload.summary, "dependency summary");
  return {
    repo_id: asNumber(payload.repo_id, "dependency repository id"),
    path: asString(payload.path, "dependency file path"),
    direction: asString(payload.direction, "dependency direction"),
    summary: {
      total: asNumber(summary.total, "dependency total"),
      resolved: asNumber(summary.resolved, "resolved dependencies"),
      unresolved: asNumber(summary.unresolved, "unresolved dependencies"),
      external: asNumber(summary.external, "external dependencies"),
      ambiguous: asNumber(summary.ambiguous, "ambiguous dependencies"),
    },
    dependencies: asArray(payload.dependencies, "dependencies").map(parseImport),
  };
}

export async function getIntelligence(repoId: number): Promise<IntelligenceReport> {
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/intelligence`),
    "intelligence report",
  );
  const statistics = asRecord(payload.statistics, "intelligence statistics");
  return {
    repo_id: asNumber(payload.repo_id, "repository id"),
    statistics: {
      files_total: asNumber(statistics.files_total, "files total"),
      files_supported: asNumber(statistics.files_supported, "supported files"),
      files_parsed: asNumber(statistics.files_parsed, "parsed files"),
      files_failed: asNumber(statistics.files_failed, "failed files"),
      files_skipped: asNumber(statistics.files_skipped, "skipped files"),
      symbols: asNumber(statistics.symbols, "symbols"),
      imports: asNumber(statistics.imports, "imports"),
      dependencies: asNumberMap(statistics.dependencies, "dependency statuses"),
      by_kind: asNumberMap(statistics.by_kind, "symbol kinds"),
      by_language: asNumberMap(statistics.by_language, "languages"),
    },
    parse_errors: asArray(payload.parse_errors, "parse errors").map((value) => {
      const record = asRecord(value, "parse error");
      return {
        path: asString(record.path, "parse error path"),
        status: asString(record.status, "parse error status"),
        error: asNullableString(record.error, "parse error message"),
      };
    }),
    run: payload.run === null ? null : parseScanRun(payload.run),
  };
}
