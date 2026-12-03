/**
 * Test discovery, static coverage and change-risk API client.
 */

import { ApiError, apiFetch } from "@/lib/api/client";

export interface TestItem {
  id: string;
  file_id: number;
  path: string;
  name: string;
  qualname: string;
  framework: string;
  confidence: string;
  reason: string;
  start_line: number;
  end_line: number;
  parent: string | null;
  discovery: string;
  direct_function_count: number;
  function_count: number;
  unresolved_calls: number;
}

export interface TestFunction {
  id: number;
  file_id: number;
  file_path: string;
  name: string;
  qualname: string;
  kind: string;
  start_line: number;
  end_line: number;
  is_exported: boolean;
  visibility: string | null;
  is_test_file: boolean;
}

export interface CallSite {
  line: number;
  col: number;
  callee: string;
  kind: string;
  confidence?: string;
  resolution?: string;
}

export interface TestRelation extends TestItem {
  depth: number;
  direct: boolean;
  chain: string[];
  call_sites: CallSite[];
  affected_by?: string[];
  minimum_depth?: number | null;
}

export interface FunctionRelation extends TestFunction {
  depth: number;
  direct: boolean;
  chain: string[];
  call_sites: CallSite[];
}

export interface Risk {
  level: string;
  factors: string[];
  explanation: string;
  direct_test_count: number;
  affected_test_count: number;
  covered: boolean;
}

export interface TestList {
  repo_id: number;
  generation: number;
  total: number;
  limit: number;
  offset: number;
  truncated: boolean;
  tests: TestItem[];
}

export interface TestDetail {
  repo_id: number;
  generation: number;
  test: TestItem;
  functions: FunctionRelation[];
}

export interface FunctionTests {
  repo_id: number;
  generation: number;
  function: TestFunction;
  total: number;
  limit: number;
  offset: number;
  risk: Risk;
  tests: TestRelation[];
}

export interface FunctionImpactItem {
  function: TestFunction;
  risk: Risk;
  impact: {
    direct_tests: TestRelation[];
    transitive_tests: TestRelation[];
    covered: boolean;
    direct_count: number;
    transitive_count: number;
  };
}

export interface TestImpact {
  repo_id: number;
  generation: number;
  functions: FunctionImpactItem[];
  tests: TestRelation[];
  uncovered_functions: TestFunction[];
  summary: {
    function_count: number;
    affected_test_count: number;
    direct_test_count: number;
    uncovered_function_count: number;
    overall_risk: string;
    partial: boolean;
  };
  limitations: string[];
}

export interface GitChangedFunction {
  path: string;
  change: string;
  name: string;
  qualname: string;
  start_line: number;
  end_line: number;
  symbol_id: number | null;
  risk: Risk;
  affected_test_ids: string[];
}

export interface GitTestImpact extends TestImpact {
  git: Record<string, unknown>;
  freshness: Record<string, unknown>;
  changed_files: Array<Record<string, unknown>>;
  changed_functions: GitChangedFunction[];
  summary: TestImpact["summary"] & { changed_function_count: number };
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

function asArray(value: unknown, what: string): unknown[] {
  if (!Array.isArray(value)) throw new ApiError(`The API returned an invalid ${what}.`);
  return value;
}

function parseTest(value: unknown): TestItem {
  const record = asRecord(value, "test");
  return {
    id: asString(record.id, "test id"),
    file_id: asNumber(record.file_id, "test file id"),
    path: asString(record.path, "test path"),
    name: asString(record.name, "test name"),
    qualname: asString(record.qualname, "test qualname"),
    framework: asString(record.framework, "test framework"),
    confidence: asString(record.confidence, "test confidence"),
    reason: asString(record.reason, "test reason"),
    start_line: asNumber(record.start_line, "test start line"),
    end_line: asNumber(record.end_line, "test end line"),
    parent: asNullableString(record.parent, "test parent"),
    discovery: asString(record.discovery, "test discovery kind"),
    direct_function_count: asNumber(record.direct_function_count, "direct function count"),
    function_count: asNumber(record.function_count, "function count"),
    unresolved_calls: asNumber(record.unresolved_calls, "unresolved call count"),
  };
}

function parseFunction(value: unknown): TestFunction {
  const record = asRecord(value, "test function");
  return {
    id: asNumber(record.id, "function id"),
    file_id: asNumber(record.file_id, "function file id"),
    file_path: asString(record.file_path, "function path"),
    name: asString(record.name, "function name"),
    qualname: asString(record.qualname, "function qualname"),
    kind: asString(record.kind, "function kind"),
    start_line: asNumber(record.start_line, "function start line"),
    end_line: asNumber(record.end_line, "function end line"),
    is_exported: asBoolean(record.is_exported, "exported flag"),
    visibility: asNullableString(record.visibility, "visibility"),
    is_test_file: asBoolean(record.is_test_file, "test-file flag"),
  };
}

function parseCallSites(value: unknown): CallSite[] {
  return asArray(value, "call sites").map((entry) => {
    const record = asRecord(entry, "call site");
    return {
      line: asNumber(record.line, "call site line"),
      col: asNumber(record.col, "call site column"),
      callee: asString(record.callee, "call site callee"),
      kind: asString(record.kind, "call site kind"),
      confidence:
        typeof record.confidence === "string" ? record.confidence : undefined,
      resolution:
        typeof record.resolution === "string" ? record.resolution : undefined,
    };
  });
}

function parseTestRelation(value: unknown): TestRelation {
  const record = asRecord(value, "test relation");
  return {
    ...parseTest(value),
    depth: asNumber(record.depth, "relation depth"),
    direct: asBoolean(record.direct, "direct flag"),
    chain: asArray(record.chain, "relation chain").map((item) =>
      asString(item, "chain entry"),
    ),
    call_sites: parseCallSites(record.call_sites),
    affected_by: Array.isArray(record.affected_by)
      ? record.affected_by.map((item) => asString(item, "affected by"))
      : undefined,
    minimum_depth:
      record.minimum_depth === undefined || record.minimum_depth === null
        ? null
        : asNumber(record.minimum_depth, "minimum depth"),
  };
}

function parseRisk(value: unknown): Risk {
  const record = asRecord(value, "risk");
  return {
    level: asString(record.level, "risk level"),
    factors: asArray(record.factors, "risk factors").map((item) =>
      asString(item, "risk factor"),
    ),
    explanation: asString(record.explanation, "risk explanation"),
    direct_test_count: asNumber(record.direct_test_count, "risk direct tests"),
    affected_test_count: asNumber(record.affected_test_count, "risk affected tests"),
    covered: asBoolean(record.covered, "risk covered flag"),
  };
}

export async function listTests(
  repoId: number,
  options: { q?: string; framework?: string; limit?: number; offset?: number } = {},
): Promise<TestList> {
  const params = new URLSearchParams();
  if (options.q) params.set("q", options.q);
  if (options.framework) params.set("framework", options.framework);
  params.set("limit", String(options.limit ?? 100));
  params.set("offset", String(options.offset ?? 0));
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/tests?${params.toString()}`),
    "test list",
  );
  return {
    repo_id: asNumber(record.repo_id, "test repo id"),
    generation: asNumber(record.generation, "test generation"),
    total: asNumber(record.total, "test total"),
    limit: asNumber(record.limit, "test limit"),
    offset: asNumber(record.offset, "test offset"),
    truncated: asBoolean(record.truncated, "test truncated flag"),
    tests: asArray(record.tests, "tests").map(parseTest),
  };
}

export async function getTest(
  repoId: number,
  testId: string,
  generation?: number,
): Promise<TestDetail> {
  const params = new URLSearchParams();
  if (generation !== undefined) params.set("generation", String(generation));
  const suffix = params.size ? `?${params.toString()}` : "";
  const record = asRecord(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/tests/${encodeURIComponent(testId)}${suffix}`,
    ),
    "test detail",
  );
  return {
    repo_id: asNumber(record.repo_id, "test detail repo id"),
    generation: asNumber(record.generation, "test detail generation"),
    test: parseTest(record.test),
    functions: asArray(record.functions, "test functions").map((entry) => {
      const item = asRecord(entry, "test function relation");
      return {
        ...parseFunction(entry),
        depth: asNumber(item.depth, "test function depth"),
        direct: asBoolean(item.direct, "test function direct"),
        chain: asArray(item.chain, "test function chain").map((part) =>
          asString(part, "chain part"),
        ),
        call_sites: parseCallSites(item.call_sites),
      };
    }),
  };
}

export async function getFunctionTests(
  repoId: number,
  symbolId: number,
  options: { depth?: number; limit?: number; generation?: number } = {},
): Promise<FunctionTests> {
  const params = new URLSearchParams();
  params.set("depth", String(options.depth ?? 6));
  params.set("limit", String(options.limit ?? 100));
  if (options.generation !== undefined) params.set("generation", String(options.generation));
  const record = asRecord(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/functions/${symbolId}/tests?${params.toString()}`,
    ),
    "function tests",
  );
  return {
    repo_id: asNumber(record.repo_id, "function tests repo id"),
    generation: asNumber(record.generation, "function tests generation"),
    function: parseFunction(record.function),
    total: asNumber(record.total, "function tests total"),
    limit: asNumber(record.limit, "function tests limit"),
    offset: asNumber(record.offset, "function tests offset"),
    risk: parseRisk(record.risk),
    tests: asArray(record.tests, "function tests").map(parseTestRelation),
  };
}

export async function postTestImpact(
  repoId: number,
  functionIds: number[],
  options: { depth?: number; generation?: number } = {},
): Promise<TestImpact> {
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/tests/impact`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        function_ids: functionIds,
        depth: options.depth ?? 6,
        generation: options.generation,
      }),
    }),
    "test impact",
  );
  return parseTestImpact(record);
}

function parseTestImpact(record: Record<string, unknown>): TestImpact {
  const summary = asRecord(record.summary, "test impact summary");
  return {
    repo_id: asNumber(record.repo_id, "impact repo id"),
    generation: asNumber(record.generation, "impact generation"),
    functions: asArray(record.functions, "impact functions").map((value) => {
      const item = asRecord(value, "impact function");
      const impact = asRecord(item.impact, "function impact detail");
      return {
        function: parseFunction(item.function),
        risk: parseRisk(item.risk),
        impact: {
          direct_tests: asArray(impact.direct_tests, "direct tests").map(parseTestRelation),
          transitive_tests: asArray(impact.transitive_tests, "transitive tests").map(
            parseTestRelation,
          ),
          covered: asBoolean(impact.covered, "impact covered"),
          direct_count: asNumber(impact.direct_count, "impact direct count"),
          transitive_count: asNumber(impact.transitive_count, "impact transitive count"),
        },
      };
    }),
    tests: asArray(record.tests, "impact tests").map(parseTestRelation),
    uncovered_functions: asArray(
      record.uncovered_functions,
      "uncovered functions",
    ).map(parseFunction),
    summary: {
      function_count: asNumber(summary.function_count, "summary function count"),
      affected_test_count: asNumber(summary.affected_test_count, "summary test count"),
      direct_test_count: asNumber(summary.direct_test_count, "summary direct count"),
      uncovered_function_count: asNumber(
        summary.uncovered_function_count,
        "summary uncovered count",
      ),
      overall_risk: asString(summary.overall_risk, "summary risk"),
      partial: asBoolean(summary.partial, "summary partial"),
    },
    limitations: asArray(record.limitations, "impact limitations").map((item) =>
      asString(item, "impact limitation"),
    ),
  };
}

export async function getGitTestImpact(
  repoId: number,
  options: { depth?: number; generation?: number } = {},
): Promise<GitTestImpact> {
  const params = new URLSearchParams();
  params.set("depth", String(options.depth ?? 6));
  if (options.generation !== undefined) params.set("generation", String(options.generation));
  const record = asRecord(
    await apiFetch<unknown>(
      `/api/v1/repos/${repoId}/tests/git-impact?${params.toString()}`,
    ),
    "git test impact",
  );
  const base = parseTestImpact(record);
  const summary = asRecord(record.summary, "git impact summary");
  return {
    ...base,
    git: asRecord(record.git, "git metadata"),
    freshness: asRecord(record.freshness, "git freshness"),
    changed_files: asArray(record.changed_files, "changed files").map((item) =>
      asRecord(item, "changed file"),
    ),
    changed_functions: asArray(record.changed_functions, "changed functions").map(
      (value) => {
        const item = asRecord(value, "changed function");
        return {
          path: asString(item.path, "changed function path"),
          change: asString(item.change, "changed function change"),
          name: asString(item.name, "changed function name"),
          qualname: asString(item.qualname, "changed function qualname"),
          start_line: asNumber(item.start_line, "changed function start"),
          end_line: asNumber(item.end_line, "changed function end"),
          symbol_id:
            item.symbol_id === null
              ? null
              : asNumber(item.symbol_id, "changed function symbol id"),
          risk: parseRisk(item.risk),
          affected_test_ids: Array.isArray(item.affected_test_ids)
            ? item.affected_test_ids.map((id) => asString(id, "affected test id"))
            : [],
        };
      },
    ),
    summary: {
      ...base.summary,
      changed_function_count: asNumber(
        summary.changed_function_count,
        "changed function count",
      ),
    },
  };
}
