/**
 * Phase 8.3 grounded AI code review client with runtime validation.
 *
 * Source evidence and provider configuration are backend-controlled. The
 * browser never supplies paths, line ranges, provider settings or API keys.
 */

import { ApiError, apiFetch } from "@/lib/api/client";
import type { AIUsage, ProviderInfo } from "@/lib/api/ai";

export const REVIEW_REQUEST_TIMEOUT_MS = 30_000;

export type ReviewScope = "working" | "staged" | "unstaged";
export type ReviewStatus = "reviewed" | "no_findings" | "insufficient_evidence";
export type FindingStatus = "confirmed" | "potential" | "recommendation";
export type FindingSeverity = "critical" | "high" | "medium" | "low" | "info";
export type FindingConfidence = "high" | "medium" | "low";

export interface ReviewAIStatus {
  enabled: boolean;
  configured: boolean;
  provider: string;
  model: string | null;
  local: boolean;
  config_error: string | null;
  limits: {
    context_tokens: number;
    output_tokens: number;
    timeout_seconds: number;
    max_retries: number;
    temperature: number;
  };
}

export interface ReviewConsent {
  required: boolean;
  consented: boolean;
  current: boolean;
  consented_at: string | null;
  config_fingerprint: string;
}

export interface ReviewLimits {
  max_changed_files: number;
  max_evidence: number;
  max_findings: number;
  max_direct_dependents: number;
  max_tests: number;
  max_depth: number;
}

export interface ReviewStatusResponse {
  repo_id: number;
  ai: ReviewAIStatus;
  consent: ReviewConsent;
  review: {
    can_review: boolean;
    blocking_reasons: string[];
    scopes: string[];
    categories: string[];
    severities: string[];
    statuses: string[];
    confidences: string[];
    limits: ReviewLimits;
  };
  index: {
    generation: number;
    last_indexed_at: string | null;
    status: string;
  };
}

export interface ReviewEvidence {
  id: string;
  path: string;
  file_id: number | null;
  start_line: number;
  end_line: number;
  language: string | null;
  evidence_type: string;
  symbol_name: string | null;
  revision: string;
  relation: string;
  snippet: string;
  truncated: boolean;
}

export interface ReviewExcludedEvidence {
  path: string;
  reason: string;
}

export interface ReviewChangedFile {
  path: string;
  old_path: string | null;
  change_type: string;
  staged: boolean;
  unstaged: boolean;
  untracked: boolean;
  binary: boolean;
  indexed: boolean;
  symbol_analysis: Record<string, unknown>;
}

export interface ReviewChangedSymbol {
  path: string | null;
  old_path: string | null;
  name: string | null;
  qualname: string | null;
  kind: string | null;
  change: string | null;
  start_line: number | null;
  end_line: number | null;
  ambiguous: boolean;
}

export interface ReviewDependent {
  path: string;
  depth: number | null;
  direct: boolean | null;
  confidence: string | null;
  relationship: string | null;
  dependency_chain: string[];
}

export interface ReviewTest {
  path: string;
  evidence: string;
  reasons: string[];
  confidence: string;
  direct: boolean;
  depth: number;
  dependency_chain: string[];
}

export interface ReviewChain {
  seed_path: string;
  dependent_path: string;
  chain: string[];
  depth: number;
  confidence: string;
  relationship: string;
}

export interface ReviewImpact {
  direct_dependents: ReviewDependent[];
  indirect_dependents: ReviewDependent[];
  suggested_tests: ReviewTest[];
  dependency_chains: ReviewChain[];
  cycle_groups: string[][];
}

export interface ReviewPreview {
  repo_id: number;
  scope: string;
  git: Record<string, unknown>;
  freshness: {
    state: string;
    message: string;
    content_verified: boolean;
    stale_files: Array<{ path: string; reason: string; components: string[] }>;
  };
  can_send: boolean;
  blocking_reasons: string[];
  provider: ProviderInfo;
  consent: ReviewConsent;
  evidence: ReviewEvidence[];
  excluded_evidence: ReviewExcludedEvidence[];
  changed_files: ReviewChangedFile[];
  changed_symbols: ReviewChangedSymbol[];
  impact: ReviewImpact;
  summary: {
    changed_file_count: number;
    changed_symbol_count: number;
    evidence_count: number;
    direct_dependents: number;
    indirect_dependents: number;
    suggested_tests: number;
    freshness_state: string | null;
  };
  context: {
    generation: number;
    evidence_count: number;
    estimated_tokens: number;
    completeness: string;
    freshness_state: string;
    content_verified: boolean;
    warnings: string[];
  };
  messages: Array<{ role: string; content: string }>;
  estimated_prompt_tokens: number;
  max_context_tokens: number;
  max_output_tokens: number;
  payload_hash: string;
  structural_facts: string[];
  limitations: string[];
  warnings: string[];
}

export interface ReviewCitation {
  evidence_id: string;
  path: string;
  start_line: number;
  end_line: number;
  revision: string | null;
  evidence_type: string | null;
  symbol: string | null;
}

export interface ReviewFinding {
  id: string;
  category: string;
  severity: FindingSeverity;
  confidence: FindingConfidence;
  status: FindingStatus;
  title: string;
  explanation: string;
  why_it_matters: string | null;
  remediation: string | null;
  path: string | null;
  start_line: number | null;
  end_line: number | null;
  revision: string | null;
  evidence_ids: string[];
  citations: ReviewCitation[];
}

export interface ReviewResult {
  repo_id: number;
  generation: number;
  scope: string;
  status: ReviewStatus;
  findings: ReviewFinding[];
  citations: ReviewCitation[];
  warnings: string[];
  summary: {
    total: number;
    by_severity: Record<string, number>;
    by_status: Record<string, number>;
    by_category: Record<string, number>;
  };
  missing_context: string | null;
  git: Record<string, unknown>;
  freshness: ReviewPreview["freshness"];
  evidence: ReviewEvidence[];
  excluded_evidence: ReviewExcludedEvidence[];
  evidence_ids: string[];
  context: ReviewPreview["context"];
  summary_context: {
    changed_file_count: number;
    changed_symbol_count: number;
    direct_dependents: number;
    indirect_dependents: number;
    suggested_tests: number;
  };
  limitations: string[];
  provider: ProviderInfo;
  usage: AIUsage | null;
  preview_hash: string;
  max_output_tokens: number;
  report_id: string | null;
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

function parseProvider(value: unknown): ProviderInfo {
  const record = asRecord(value, "review provider");
  return {
    name: asString(record.name, "provider name"),
    model: asNullableString(record.model, "provider model"),
    local: asBoolean(record.local, "provider local"),
  };
}

function parseConsent(value: unknown): ReviewConsent {
  const record = asRecord(value, "review consent");
  return {
    required: asBoolean(record.required, "consent required"),
    consented: asBoolean(record.consented, "consented"),
    current: asBoolean(record.current, "consent current"),
    consented_at: asNullableString(record.consented_at, "consented at"),
    config_fingerprint: asString(record.config_fingerprint, "consent fingerprint"),
  };
}

function parseEvidence(value: unknown): ReviewEvidence {
  const record = asRecord(value, "review evidence");
  return {
    id: asString(record.id, "evidence id"),
    path: asString(record.path, "evidence path"),
    file_id: asNullableNumber(record.file_id, "evidence file id"),
    start_line: asNumber(record.start_line, "evidence start line"),
    end_line: asNumber(record.end_line, "evidence end line"),
    language: asNullableString(record.language, "evidence language"),
    evidence_type: asString(record.evidence_type, "evidence type"),
    symbol_name: asNullableString(record.symbol_name, "evidence symbol"),
    revision: asString(record.revision, "evidence revision"),
    relation: asString(record.relation, "evidence relation"),
    snippet: asString(record.snippet, "evidence snippet"),
    truncated: asBoolean(record.truncated, "evidence truncation"),
  };
}

function parseExcluded(value: unknown): ReviewExcludedEvidence {
  const record = asRecord(value, "excluded evidence");
  return {
    path: asString(record.path, "excluded path"),
    reason: asString(record.reason, "excluded reason"),
  };
}

function parseChangedFile(value: unknown): ReviewChangedFile {
  const record = asRecord(value, "review changed file");
  return {
    path: asString(record.path, "changed file path"),
    old_path: asNullableString(record.old_path, "changed file old path"),
    change_type: asString(record.change_type, "change type"),
    staged: asBoolean(record.staged, "staged"),
    unstaged: asBoolean(record.unstaged, "unstaged"),
    untracked: asBoolean(record.untracked, "untracked"),
    binary: asBoolean(record.binary, "binary"),
    indexed: asBoolean(record.indexed, "indexed"),
    symbol_analysis: asRecord(record.symbol_analysis, "symbol analysis"),
  };
}

function parseChangedSymbol(value: unknown): ReviewChangedSymbol {
  const record = asRecord(value, "changed symbol");
  return {
    path: asNullableString(record.path, "symbol path"),
    old_path: asNullableString(record.old_path, "symbol old path"),
    name: asNullableString(record.name, "symbol name"),
    qualname: asNullableString(record.qualname, "symbol qualified name"),
    kind: asNullableString(record.kind, "symbol kind"),
    change: asNullableString(record.change, "symbol change"),
    start_line: asNullableNumber(record.start_line, "symbol start line"),
    end_line: asNullableNumber(record.end_line, "symbol end line"),
    ambiguous: asBoolean(record.ambiguous, "symbol ambiguity"),
  };
}

function parseDependent(value: unknown): ReviewDependent {
  const record = asRecord(value, "review dependent");
  return {
    path: asString(record.path, "dependent path"),
    depth: asNullableNumber(record.depth, "dependent depth"),
    direct: record.direct === null ? null : asBoolean(record.direct, "dependent direct"),
    confidence: asNullableString(record.confidence, "dependent confidence"),
    relationship: asNullableString(record.relationship, "dependent relationship"),
    dependency_chain: asStringArray(record.dependency_chain, "dependent chain"),
  };
}

function parseTest(value: unknown): ReviewTest {
  const record = asRecord(value, "review test");
  return {
    path: asString(record.path, "test path"),
    evidence: asString(record.evidence, "test evidence"),
    reasons: asStringArray(record.reasons, "test reasons"),
    confidence: asString(record.confidence, "test confidence"),
    direct: asBoolean(record.direct, "test direct"),
    depth: asNumber(record.depth, "test depth"),
    dependency_chain: asStringArray(record.dependency_chain, "test chain"),
  };
}

function parseChain(value: unknown): ReviewChain {
  const record = asRecord(value, "review chain");
  return {
    seed_path: asString(record.seed_path, "chain seed"),
    dependent_path: asString(record.dependent_path, "chain dependent"),
    chain: asStringArray(record.chain, "chain path"),
    depth: asNumber(record.depth, "chain depth"),
    confidence: asString(record.confidence, "chain confidence"),
    relationship: asString(record.relationship, "chain relationship"),
  };
}

function parseImpact(value: unknown): ReviewImpact {
  const record = asRecord(value, "review impact");
  return {
    direct_dependents: asArray(record.direct_dependents, "direct dependents").map(parseDependent),
    indirect_dependents: asArray(record.indirect_dependents, "indirect dependents").map(parseDependent),
    suggested_tests: asArray(record.suggested_tests, "suggested tests").map(parseTest),
    dependency_chains: asArray(record.dependency_chains, "dependency chains").map(parseChain),
    cycle_groups: asArray(record.cycle_groups, "cycle groups").map((group) =>
      asStringArray(group, "cycle group"),
    ),
  };
}

function parseFreshness(value: unknown): ReviewPreview["freshness"] {
  const record = asRecord(value, "review freshness");
  return {
    state: asString(record.state, "freshness state"),
    message: asString(record.message, "freshness message"),
    content_verified: asBoolean(record.content_verified, "content verified"),
    stale_files: asArray(record.stale_files, "stale files").map((item) => {
      const entry = asRecord(item, "stale file");
      return {
        path: asString(entry.path, "stale file path"),
        reason: asString(entry.reason, "stale file reason"),
        components: asStringArray(entry.components, "stale components"),
      };
    }),
  };
}

function parseContext(value: unknown): ReviewPreview["context"] {
  const record = asRecord(value, "review context");
  return {
    generation: asNumber(record.generation, "context generation"),
    evidence_count: asNumber(record.evidence_count, "context evidence count"),
    estimated_tokens: asNumber(record.estimated_tokens, "context tokens"),
    completeness: asString(record.completeness, "context completeness"),
    freshness_state: asString(record.freshness_state, "context freshness"),
    content_verified: asBoolean(record.content_verified, "context content verified"),
    warnings: asStringArray(record.warnings, "context warnings"),
  };
}

function parseCitation(value: unknown): ReviewCitation {
  const record = asRecord(value, "review citation");
  return {
    evidence_id: asString(record.evidence_id, "citation evidence id"),
    path: asString(record.path, "citation path"),
    start_line: asNumber(record.start_line, "citation start line"),
    end_line: asNumber(record.end_line, "citation end line"),
    revision: asNullableString(record.revision, "citation revision"),
    evidence_type: asNullableString(record.evidence_type, "citation evidence type"),
    symbol: asNullableString(record.symbol, "citation symbol"),
  };
}

function parseFinding(value: unknown): ReviewFinding {
  const record = asRecord(value, "review finding");
  const severity = asString(record.severity, "finding severity");
  const confidence = asString(record.confidence, "finding confidence");
  const status = asString(record.status, "finding status");
  if (!["critical", "high", "medium", "low", "info"].includes(severity)) {
    throw new ApiError("The API returned an invalid finding severity.");
  }
  if (!["high", "medium", "low"].includes(confidence)) {
    throw new ApiError("The API returned an invalid finding confidence.");
  }
  if (!["confirmed", "potential", "recommendation"].includes(status)) {
    throw new ApiError("The API returned an invalid finding status.");
  }
  return {
    id: asString(record.id, "finding id"),
    category: asString(record.category, "finding category"),
    severity: severity as FindingSeverity,
    confidence: confidence as FindingConfidence,
    status: status as FindingStatus,
    title: asString(record.title, "finding title"),
    explanation: asString(record.explanation, "finding explanation"),
    why_it_matters: asNullableString(record.why_it_matters, "finding impact"),
    remediation: asNullableString(record.remediation, "finding remediation"),
    path: asNullableString(record.path, "finding path"),
    start_line: asNullableNumber(record.start_line, "finding start line"),
    end_line: asNullableNumber(record.end_line, "finding end line"),
    revision: asNullableString(record.revision, "finding revision"),
    evidence_ids: asStringArray(record.evidence_ids, "finding evidence ids"),
    citations: asArray(record.citations, "finding citations").map(parseCitation),
  };
}

function parseSummary(value: unknown): ReviewResult["summary"] {
  const record = asRecord(value, "review summary");
  const numericMap = (raw: unknown, what: string): Record<string, number> => {
    const map = asRecord(raw, what);
    return Object.fromEntries(
      Object.entries(map).map(([key, item]) => [key, asNumber(item, what)]),
    );
  };
  return {
    total: asNumber(record.total, "summary total"),
    by_severity: numericMap(record.by_severity, "severity summary"),
    by_status: numericMap(record.by_status, "status summary"),
    by_category: numericMap(record.by_category, "category summary"),
  };
}

export async function getReviewStatus(repoId: number): Promise<ReviewStatusResponse> {
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/review/status`, {
      timeoutMs: REVIEW_REQUEST_TIMEOUT_MS,
    }),
    "review status",
  );
  const ai = asRecord(payload.ai, "review AI status");
  const limits = asRecord(ai.limits, "review AI limits");
  const review = asRecord(payload.review, "review capabilities");
  const reviewLimits = asRecord(review.limits, "review limits");
  const index = asRecord(payload.index, "review index");
  return {
    repo_id: asNumber(payload.repo_id, "review repository id"),
    ai: {
      enabled: asBoolean(ai.enabled, "AI enabled"),
      configured: asBoolean(ai.configured, "AI configured"),
      provider: asString(ai.provider, "AI provider"),
      model: asNullableString(ai.model, "AI model"),
      local: asBoolean(ai.local, "AI local"),
      config_error: asNullableString(ai.config_error, "AI config error"),
      limits: {
        context_tokens: asNumber(limits.context_tokens, "context tokens"),
        output_tokens: asNumber(limits.output_tokens, "output tokens"),
        timeout_seconds: asNumber(limits.timeout_seconds, "timeout seconds"),
        max_retries: asNumber(limits.max_retries, "max retries"),
        temperature: asNumber(limits.temperature, "temperature"),
      },
    },
    consent: parseConsent(payload.consent),
    review: {
      can_review: asBoolean(review.can_review, "can review"),
      blocking_reasons: asStringArray(review.blocking_reasons, "review blocking reasons"),
      scopes: asStringArray(review.scopes, "review scopes"),
      categories: asStringArray(review.categories, "review categories"),
      severities: asStringArray(review.severities, "review severities"),
      statuses: asStringArray(review.statuses, "review statuses"),
      confidences: asStringArray(review.confidences, "review confidences"),
      limits: {
        max_changed_files: asNumber(reviewLimits.max_changed_files, "max changed files"),
        max_evidence: asNumber(reviewLimits.max_evidence, "max evidence"),
        max_findings: asNumber(reviewLimits.max_findings, "max findings"),
        max_direct_dependents: asNumber(reviewLimits.max_direct_dependents, "max dependents"),
        max_tests: asNumber(reviewLimits.max_tests, "max tests"),
        max_depth: asNumber(reviewLimits.max_depth, "max depth"),
      },
    },
    index: {
      generation: asNumber(index.generation, "index generation"),
      last_indexed_at: asNullableString(index.last_indexed_at, "last indexed"),
      status: asString(index.status, "index status"),
    },
  };
}

export async function previewReview(repoId: number, scope: ReviewScope): Promise<ReviewPreview> {
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/review/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scope }),
      timeoutMs: REVIEW_REQUEST_TIMEOUT_MS,
    }),
    "review preview",
  );
  const summary = asRecord(payload.summary, "review preview summary");
  return {
    repo_id: asNumber(payload.repo_id, "review repository id"),
    scope: asString(payload.scope, "review scope"),
    git: asRecord(payload.git, "review git"),
    freshness: parseFreshness(payload.freshness),
    can_send: asBoolean(payload.can_send, "can send"),
    blocking_reasons: asStringArray(payload.blocking_reasons, "blocking reasons"),
    provider: parseProvider(payload.provider),
    consent: parseConsent(payload.consent),
    evidence: asArray(payload.evidence, "review evidence").map(parseEvidence),
    excluded_evidence: asArray(payload.excluded_evidence, "excluded evidence").map(parseExcluded),
    changed_files: asArray(payload.changed_files, "changed files").map(parseChangedFile),
    changed_symbols: asArray(payload.changed_symbols, "changed symbols").map(parseChangedSymbol),
    impact: parseImpact(payload.impact),
    summary: {
      changed_file_count: asNumber(summary.changed_file_count, "changed file count"),
      changed_symbol_count: asNumber(summary.changed_symbol_count, "changed symbol count"),
      evidence_count: asNumber(summary.evidence_count, "evidence count"),
      direct_dependents: asNumber(summary.direct_dependents, "direct dependents"),
      indirect_dependents: asNumber(summary.indirect_dependents, "indirect dependents"),
      suggested_tests: asNumber(summary.suggested_tests, "suggested tests"),
      freshness_state: asNullableString(summary.freshness_state, "freshness state"),
    },
    context: parseContext(payload.context),
    messages: asArray(payload.messages, "review messages").map((item) => {
      const message = asRecord(item, "review message");
      return {
        role: asString(message.role, "message role"),
        content: asString(message.content, "message content"),
      };
    }),
    estimated_prompt_tokens: asNumber(payload.estimated_prompt_tokens, "prompt tokens"),
    max_context_tokens: asNumber(payload.max_context_tokens, "max context tokens"),
    max_output_tokens: asNumber(payload.max_output_tokens, "max output tokens"),
    payload_hash: asString(payload.payload_hash, "payload hash"),
    structural_facts: asStringArray(payload.structural_facts, "structural facts"),
    limitations: asStringArray(payload.limitations, "limitations"),
    warnings: asStringArray(payload.warnings, "warnings"),
  };
}

export async function executeReview(
  repoId: number,
  scope: ReviewScope,
  previewHash: string,
): Promise<ReviewResult> {
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/review`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scope, preview_hash: previewHash }),
      timeoutMs: REVIEW_REQUEST_TIMEOUT_MS,
    }),
    "review result",
  );
  const status = asString(payload.status, "review status");
  if (!["reviewed", "no_findings", "insufficient_evidence"].includes(status)) {
    throw new ApiError("The API returned an invalid review status.");
  }
  const summaryContext = asRecord(payload.summary_context, "review summary context");
  const usage = payload.usage === null ? null : asRecord(payload.usage, "review usage");
  return {
    repo_id: asNumber(payload.repo_id, "review repository id"),
    generation: asNumber(payload.generation, "review generation"),
    scope: asString(payload.scope, "review scope"),
    status: status as ReviewStatus,
    findings: asArray(payload.findings, "review findings").map(parseFinding),
    citations: asArray(payload.citations, "review citations").map(parseCitation),
    warnings: asStringArray(payload.warnings, "review warnings"),
    summary: parseSummary(payload.summary),
    missing_context: asNullableString(payload.missing_context, "missing context"),
    git: asRecord(payload.git, "review git"),
    freshness: parseFreshness(payload.freshness),
    evidence: asArray(payload.evidence, "review evidence").map(parseEvidence),
    excluded_evidence: asArray(payload.excluded_evidence, "excluded evidence").map(parseExcluded),
    evidence_ids: asStringArray(payload.evidence_ids, "evidence ids"),
    context: parseContext(payload.context),
    summary_context: {
      changed_file_count: asNumber(summaryContext.changed_file_count, "changed file count"),
      changed_symbol_count: asNumber(summaryContext.changed_symbol_count, "changed symbol count"),
      direct_dependents: asNumber(summaryContext.direct_dependents, "direct dependents"),
      indirect_dependents: asNumber(summaryContext.indirect_dependents, "indirect dependents"),
      suggested_tests: asNumber(summaryContext.suggested_tests, "suggested tests"),
    },
    limitations: asStringArray(payload.limitations, "limitations"),
    provider: parseProvider(payload.provider),
    usage: usage
      ? {
          prompt_tokens: asNumber(usage.prompt_tokens, "prompt tokens"),
          completion_tokens: asNumber(usage.completion_tokens, "completion tokens"),
          total_tokens: asNumber(usage.total_tokens, "total tokens"),
          estimated: asBoolean(usage.estimated, "usage estimated"),
        }
      : null,
    preview_hash: asString(payload.preview_hash, "preview hash"),
    max_output_tokens: asNumber(payload.max_output_tokens, "max output tokens"),
    report_id: asNullableString(payload.report_id, "report id"),
  };
}

export type ReviewReportFormat = "markdown" | "json";

export interface ReviewReportContent {
  content: string;
  filename: string;
  format: ReviewReportFormat;
  mediaType: string;
}

function filenameFromDisposition(value: string | null): string | null {
  if (!value) return null;
  const match = /filename="?([^";]+)"?/i.exec(value);
  return match ? match[1] : null;
}

export async function fetchReviewReport(
  repoId: number,
  reportId: string,
  format: ReviewReportFormat,
): Promise<ReviewReportContent> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), REVIEW_REQUEST_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(
      `/api/v1/repos/${repoId}/review/reports/${encodeURIComponent(reportId)}?format=${format}`,
      {
        headers: { Accept: format === "json" ? "application/json" : "text/markdown" },
        cache: "no-store",
        signal: controller.signal,
      },
    );
  } catch {
    if (controller.signal.aborted) {
      throw new ApiError("The review report request timed out.");
    }
    throw new ApiError("The review report could not be downloaded. Is the API running?");
  } finally {
    clearTimeout(timeout);
  }
  if (!response.ok) {
    let message = `Report export failed with status ${response.status}.`;
    let code: string | undefined;
    try {
      const payload = (await response.json()) as { error?: { message?: string; code?: string } };
      message = payload.error?.message ?? message;
      code = payload.error?.code;
    } catch {
      // Keep the status-based fallback.
    }
    throw new ApiError(message, { status: response.status, code });
  }
  const content = await response.text();
  const filename =
    filenameFromDisposition(response.headers.get("content-disposition")) ??
    `repoatlas-review-${reportId}.${format === "json" ? "json" : "md"}`;
  return {
    content,
    filename,
    format,
    mediaType: response.headers.get("content-type") ?? "",
  };
}
