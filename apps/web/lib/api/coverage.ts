/**
 * Runtime coverage API client: import, summaries, source/function mapping and
 * coverage-aware impact. Aggregate coverage is never treated as per-test proof.
 */

import { ApiError, apiFetch } from "@/lib/api/client";

export type CoverageFormat = "auto" | "coverage_xml" | "cobertura" | "lcov";

export interface CoverageFreshness {
  status: string;
  reasons: string[];
  report_generation: number;
  current_generation: number;
  revision: string | null;
  current_revision: string | null;
  matched_files: number;
  unmatched_files: number;
  stale_files: string[];
  stale_file_count: number;
}

export interface CoverageReport {
  id: number;
  repo_id: number;
  format: string;
  source_name: string | null;
  revision: string | null;
  report_timestamp: string | null;
  imported_at: string;
  index_generation: number;
  is_active: boolean;
  matched_files: number;
  unmatched_files: number;
  executable_lines: number;
  covered_lines: number;
  uncovered_lines: number;
  branch_covered: number;
  branch_total: number;
  line_rate: number | null;
  summary: Record<string, unknown>;
  warnings: string[];
  freshness: CoverageFreshness;
}

export interface CoverageReportList {
  repo_id: number;
  generation: number;
  reports: CoverageReport[];
  active_report_id: number | null;
}

export interface CoverageSummary {
  repo_id: number;
  generation: number;
  report: CoverageReport;
  file_records: number;
  function_records: number;
}

export interface CoverageFile {
  id: number;
  report_id: number;
  file_id: number | null;
  path: string;
  matched: boolean;
  status: string;
  executable_lines: number;
  covered_lines: number;
  uncovered_lines: number;
  line_rate: number | null;
  branch_covered: number;
  branch_total: number;
  warnings: string[];
}

export interface CoverageFileList {
  repo_id: number;
  report_id: number;
  total: number;
  limit: number;
  offset: number;
  files: CoverageFile[];
}

export interface CoverageLine {
  line: number;
  hits: number | null;
  covered: boolean;
}

export interface CoverageFunction {
  id: number;
  symbol_id: number | null;
  path: string;
  name: string;
  qualname: string;
  kind: string;
  start_line: number;
  end_line: number;
  status: string;
  executable_lines: number;
  covered_lines: number;
  uncovered_lines: number;
  line_rate: number | null;
  mapping_confidence: string;
  warnings: string[];
}

export interface CoverageFileDetail {
  repo_id: number;
  report_id: number;
  file: CoverageFile;
  lines: CoverageLine[];
  lines_truncated: boolean;
  functions: CoverageFunction[];
}

export interface CoverageFunctionDetail {
  repo_id: number;
  generation: number;
  report: CoverageReport | null;
  function: {
    id: number;
    name: string;
    qualname: string;
    kind: string;
    file_id: number;
    path: string;
    start_line: number;
    end_line: number;
  };
  coverage: (CoverageFunction & { freshness?: CoverageFreshness }) | null;
  coverage_status: string;
  static_tests: Array<{
    id: string;
    name: string;
    path: string;
    start_line: number;
    depth: number;
    direct: boolean;
    chain: string[];
  }>;
  limitations: string[];
}

export interface CoveragePreview {
  repo_id: number;
  generation: number;
  format: string;
  revision: string | null;
  report_timestamp: string | null;
  summary: {
    file_count: number;
    matched_files: number;
    unmatched_files: number;
    executable_lines: number;
    covered_lines: number;
    uncovered_lines: number;
    line_rate: number | null;
    branch_covered: number;
    branch_total: number;
  };
  matched_files: Array<Record<string, unknown>>;
  unmatched_files: Array<Record<string, unknown>>;
  truncated: boolean;
  warnings: string[];
}

export interface CoverageImpact {
  repo_id: number;
  generation: number;
  functions: Array<{
    function: Record<string, unknown>;
    risk: Record<string, unknown>;
    impact: Record<string, unknown>;
    coverage: CoverageFunction | null;
  }>;
  tests: Array<Record<string, unknown>>;
  uncovered_functions: Array<Record<string, unknown>>;
  summary: Record<string, unknown>;
  limitations: string[];
  report: CoverageReport | null;
  changed_functions?: Array<Record<string, unknown>>;
  git?: Record<string, unknown>;
  freshness?: Record<string, unknown>;
  changed_files?: Array<Record<string, unknown>>;
}

function asRecord(value: unknown, what: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ApiError(`Unexpected ${what} response from the API.`);
  }
  return value as Record<string, unknown>;
}

function asString(value: unknown, what: string): string {
  if (typeof value !== "string") throw new ApiError(`The API returned an invalid ${what}.`);
  return value;
}

function asNumber(value: unknown, what: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asBoolean(value: unknown, what: string): boolean {
  if (typeof value !== "boolean") throw new ApiError(`The API returned an invalid ${what}.`);
  return value;
}

function asNullableString(value: unknown, what: string): string | null {
  return value === null ? null : asString(value, what);
}

function asNullableNumber(value: unknown, what: string): number | null {
  return value === null ? null : asNumber(value, what);
}

function asArray(value: unknown, what: string): unknown[] {
  if (!Array.isArray(value)) throw new ApiError(`The API returned an invalid ${what}.`);
  return value;
}

function parseReport(value: unknown): CoverageReport {
  const record = asRecord(value, "coverage report");
  return {
    id: asNumber(record.id, "report id"),
    repo_id: asNumber(record.repo_id, "report repository id"),
    format: asString(record.format, "report format"),
    source_name: asNullableString(record.source_name, "report source"),
    revision: asNullableString(record.revision, "report revision"),
    report_timestamp: asNullableString(record.report_timestamp, "report timestamp"),
    imported_at: asString(record.imported_at, "report import time"),
    index_generation: asNumber(record.index_generation, "report generation"),
    is_active: asBoolean(record.is_active, "report active flag"),
    matched_files: asNumber(record.matched_files, "matched files"),
    unmatched_files: asNumber(record.unmatched_files, "unmatched files"),
    executable_lines: asNumber(record.executable_lines, "executable lines"),
    covered_lines: asNumber(record.covered_lines, "covered lines"),
    uncovered_lines: asNumber(record.uncovered_lines, "uncovered lines"),
    branch_covered: asNumber(record.branch_covered, "branch covered"),
    branch_total: asNumber(record.branch_total, "branch total"),
    line_rate: asNullableNumber(record.line_rate, "line rate"),
    summary: asRecord(record.summary, "report summary"),
    warnings: asArray(record.warnings, "report warnings").map((item) =>
      asString(item, "report warning"),
    ),
    freshness: parseFreshness(record.freshness),
  };
}

function parseFreshness(value: unknown): CoverageFreshness {
  const record = asRecord(value, "coverage freshness");
  return {
    status: asString(record.status, "freshness status"),
    reasons: asArray(record.reasons, "freshness reasons").map((item) =>
      asString(item, "freshness reason"),
    ),
    report_generation: asNumber(record.report_generation, "report generation"),
    current_generation: asNumber(record.current_generation, "current generation"),
    revision: asNullableString(record.revision, "freshness revision"),
    current_revision: asNullableString(record.current_revision, "current revision"),
    matched_files: asNumber(record.matched_files, "freshness matched files"),
    unmatched_files: asNumber(record.unmatched_files, "freshness unmatched files"),
    stale_files: asArray(record.stale_files, "stale files").map((item) =>
      asString(item, "stale file"),
    ),
    stale_file_count: asNumber(record.stale_file_count, "stale file count"),
  };
}

function parseFile(value: unknown): CoverageFile {
  const record = asRecord(value, "coverage file");
  return {
    id: asNumber(record.id, "coverage file id"),
    report_id: asNumber(record.report_id, "coverage report id"),
    file_id: record.file_id === null ? null : asNumber(record.file_id, "file id"),
    path: asString(record.path, "coverage path"),
    matched: asBoolean(record.matched, "coverage matched flag"),
    status: asString(record.status, "coverage file status"),
    executable_lines: asNumber(record.executable_lines, "file executable lines"),
    covered_lines: asNumber(record.covered_lines, "file covered lines"),
    uncovered_lines: asNumber(record.uncovered_lines, "file uncovered lines"),
    line_rate: asNullableNumber(record.line_rate, "file line rate"),
    branch_covered: asNumber(record.branch_covered, "file branch covered"),
    branch_total: asNumber(record.branch_total, "file branch total"),
    warnings: asArray(record.warnings, "file warnings").map((item) =>
      asString(item, "file warning"),
    ),
  };
}

function parseFunction(value: unknown): CoverageFunction {
  const record = asRecord(value, "coverage function");
  return {
    id: asNumber(record.id, "coverage function id"),
    symbol_id: record.symbol_id === null ? null : asNumber(record.symbol_id, "symbol id"),
    path: asString(record.path, "function path"),
    name: asString(record.name, "function name"),
    qualname: asString(record.qualname, "function qualname"),
    kind: asString(record.kind, "function kind"),
    start_line: asNumber(record.start_line, "function start"),
    end_line: asNumber(record.end_line, "function end"),
    status: asString(record.status, "function coverage status"),
    executable_lines: asNumber(record.executable_lines, "function executable lines"),
    covered_lines: asNumber(record.covered_lines, "function covered lines"),
    uncovered_lines: asNumber(record.uncovered_lines, "function uncovered lines"),
    line_rate: asNullableNumber(record.line_rate, "function line rate"),
    mapping_confidence: asString(record.mapping_confidence, "mapping confidence"),
    warnings: asArray(record.warnings, "function warnings").map((item) =>
      asString(item, "function warning"),
    ),
  };
}

export async function previewCoverage(
  repoId: number,
  input: { format: CoverageFormat; content: string; revision?: string; generation?: number },
): Promise<CoveragePreview> {
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/coverage/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
      timeoutMs: 30_000,
    }),
    "coverage preview",
  );
  const summary = asRecord(record.summary, "coverage preview summary");
  return {
    repo_id: asNumber(record.repo_id, "preview repo id"),
    generation: asNumber(record.generation, "preview generation"),
    format: asString(record.format, "preview format"),
    revision: asNullableString(record.revision, "preview revision"),
    report_timestamp: asNullableString(record.report_timestamp, "preview timestamp"),
    summary: {
      file_count: asNumber(summary.file_count, "file count"),
      matched_files: asNumber(summary.matched_files, "matched files"),
      unmatched_files: asNumber(summary.unmatched_files, "unmatched files"),
      executable_lines: asNumber(summary.executable_lines, "executable lines"),
      covered_lines: asNumber(summary.covered_lines, "covered lines"),
      uncovered_lines: asNumber(summary.uncovered_lines, "uncovered lines"),
      line_rate: asNullableNumber(summary.line_rate, "line rate"),
      branch_covered: asNumber(summary.branch_covered, "branch covered"),
      branch_total: asNumber(summary.branch_total, "branch total"),
    },
    matched_files: asArray(record.matched_files, "matched files").map((item) =>
      asRecord(item, "matched file"),
    ),
    unmatched_files: asArray(record.unmatched_files, "unmatched files").map((item) =>
      asRecord(item, "unmatched file"),
    ),
    truncated: asBoolean(record.truncated, "preview truncated"),
    warnings: asArray(record.warnings, "preview warnings").map((item) =>
      asString(item, "preview warning"),
    ),
  };
}

export async function importCoverage(
  repoId: number,
  input: {
    format: CoverageFormat;
    content: string;
    sourceName?: string;
    revision?: string;
    generation?: number;
  },
): Promise<CoverageReport> {
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/coverage/import`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        format: input.format,
        content: input.content,
        source_name: input.sourceName,
        revision: input.revision,
        generation: input.generation,
        confirm: true,
      }),
      timeoutMs: 30_000,
    }),
    "coverage import",
  );
  return parseReport(record);
}

export async function listCoverageReports(
  repoId: number,
): Promise<CoverageReportList> {
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/coverage`),
    "coverage reports",
  );
  return {
    repo_id: asNumber(record.repo_id, "reports repo id"),
    generation: asNumber(record.generation, "reports generation"),
    reports: asArray(record.reports, "reports").map(parseReport),
    active_report_id:
      record.active_report_id === null
        ? null
        : asNumber(record.active_report_id, "active report id"),
  };
}

export async function getCoverageSummary(
  repoId: number,
  reportId?: number,
): Promise<CoverageSummary> {
  const params = new URLSearchParams();
  if (reportId !== undefined) params.set("report_id", String(reportId));
  const suffix = params.size ? `?${params.toString()}` : "";
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/coverage/summary${suffix}`),
    "coverage summary",
  );
  return {
    repo_id: asNumber(record.repo_id, "summary repo id"),
    generation: asNumber(record.generation, "summary generation"),
    report: parseReport(record.report),
    file_records: asNumber(record.file_records, "file records"),
    function_records: asNumber(record.function_records, "function records"),
  };
}

export async function listCoverageFiles(
  repoId: number,
  reportId: number,
  options: { q?: string; status?: string; limit?: number; offset?: number } = {},
): Promise<CoverageFileList> {
  const params = new URLSearchParams({ report_id: String(reportId) });
  if (options.q) params.set("q", options.q);
  if (options.status) params.set("status", options.status);
  params.set("limit", String(options.limit ?? 100));
  params.set("offset", String(options.offset ?? 0));
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/coverage/files?${params.toString()}`),
    "coverage files",
  );
  return {
    repo_id: asNumber(record.repo_id, "files repo id"),
    report_id: asNumber(record.report_id, "files report id"),
    total: asNumber(record.total, "files total"),
    limit: asNumber(record.limit, "files limit"),
    offset: asNumber(record.offset, "files offset"),
    files: asArray(record.files, "coverage files").map(parseFile),
  };
}

export async function getCoverageFile(
  repoId: number,
  reportId: number,
  fileId: number,
): Promise<CoverageFileDetail> {
  const record = asRecord(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/coverage/files/${fileId}?report_id=${reportId}`,
    ),
    "coverage file detail",
  );
  return {
    repo_id: asNumber(record.repo_id, "file detail repo id"),
    report_id: asNumber(record.report_id, "file detail report id"),
    file: parseFile(record.file),
    lines: asArray(record.lines, "coverage lines").map((value) => {
      const line = asRecord(value, "coverage line");
      return {
        line: asNumber(line.line, "line number"),
        hits: line.hits === null ? null : asNumber(line.hits, "line hits"),
        covered: asBoolean(line.covered, "line covered"),
      };
    }),
    lines_truncated: asBoolean(record.lines_truncated, "lines truncated"),
    functions: asArray(record.functions, "coverage functions").map(parseFunction),
  };
}

export async function getFunctionCoverage(
  repoId: number,
  symbolId: number,
  reportId?: number,
): Promise<CoverageFunctionDetail> {
  const params = new URLSearchParams();
  if (reportId !== undefined) params.set("report_id", String(reportId));
  const suffix = params.size ? `?${params.toString()}` : "";
  const record = asRecord(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/coverage/functions/${symbolId}${suffix}`,
    ),
    "function coverage",
  );
  const coverageRecord =
    record.coverage === null ? null : asRecord(record.coverage, "function coverage");
  return {
    repo_id: asNumber(record.repo_id, "function coverage repo id"),
    generation: asNumber(record.generation, "function coverage generation"),
    report: record.report === null ? null : parseReport(record.report),
    function: asRecord(record.function, "covered function") as CoverageFunctionDetail["function"],
    coverage: coverageRecord
      ? {
          ...parseFunction(coverageRecord),
          freshness:
            coverageRecord.freshness === undefined
              ? undefined
              : parseFreshness(coverageRecord.freshness),
        }
      : null,
    coverage_status: asString(record.coverage_status, "coverage status"),
    static_tests: asArray(record.static_tests, "static tests").map((value) => {
      const item = asRecord(value, "static test");
      return {
        id: asString(item.id, "static test id"),
        name: asString(item.name, "static test name"),
        path: asString(item.path, "static test path"),
        start_line: asNumber(item.start_line, "static test line"),
        depth: asNumber(item.depth, "static test depth"),
        direct: asBoolean(item.direct, "static test direct"),
        chain: asArray(item.chain, "static test chain").map((part) =>
          asString(part, "static test chain part"),
        ),
      };
    }),
    limitations: asArray(record.limitations, "coverage limitations").map((item) =>
      asString(item, "coverage limitation"),
    ),
  };
}

export async function postCoverageImpact(
  repoId: number,
  functionIds: number[],
  reportId?: number,
): Promise<CoverageImpact> {
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/coverage/impact`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ function_ids: functionIds, report_id: reportId }),
    }),
    "coverage impact",
  );
  return parseImpact(record);
}

export async function getCoverageGitImpact(
  repoId: number,
  reportId?: number,
): Promise<CoverageImpact> {
  const params = new URLSearchParams();
  if (reportId !== undefined) params.set("report_id", String(reportId));
  const suffix = params.size ? `?${params.toString()}` : "";
  const record = asRecord(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/coverage/git-impact${suffix}`,
    ),
    "coverage git impact",
  );
  return parseImpact(record);
}

function parseImpact(record: Record<string, unknown>): CoverageImpact {
  return {
    repo_id: asNumber(record.repo_id, "impact repo id"),
    generation: asNumber(record.generation, "impact generation"),
    functions: asArray(record.functions, "impact functions").map((value) => {
      const item = asRecord(value, "impact function");
      return {
        function: asRecord(item.function, "impact function identity"),
        risk: asRecord(item.risk, "impact risk"),
        impact: asRecord(item.impact, "impact detail"),
        coverage:
          item.coverage === null || item.coverage === undefined
            ? null
            : parseFunction(item.coverage),
      };
    }),
    tests: asArray(record.tests, "impact tests").map((item) =>
      asRecord(item, "impact test"),
    ),
    uncovered_functions: asArray(
      record.uncovered_functions,
      "uncovered functions",
    ).map((item) => asRecord(item, "uncovered function")),
    summary: asRecord(record.summary, "impact summary"),
    limitations: asArray(record.limitations, "impact limitations").map((item) =>
      asString(item, "impact limitation"),
    ),
    report: record.report === null ? null : parseReport(record.report),
    changed_functions: Array.isArray(record.changed_functions)
      ? record.changed_functions.map((item) => asRecord(item, "changed function"))
      : undefined,
    git: record.git === undefined ? undefined : asRecord(record.git, "git"),
    freshness:
      record.freshness === undefined ? undefined : asRecord(record.freshness, "freshness"),
    changed_files: Array.isArray(record.changed_files)
      ? record.changed_files.map((item) => asRecord(item, "changed file"))
      : undefined,
  };
}
