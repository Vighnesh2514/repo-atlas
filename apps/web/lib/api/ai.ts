/**
 * AI assistant API client with runtime validation.
 *
 * The browser only talks to same-origin `/api/*`; provider configuration and
 * API keys never enter this module.
 */

import { ApiError, apiFetch } from "@/lib/api/client";

export interface AILimits {
  context_tokens: number;
  output_tokens: number;
  timeout_seconds: number;
  max_retries: number;
  temperature: number;
}

export interface AIStatus {
  enabled: boolean;
  configured: boolean;
  provider: string;
  model: string | null;
  local: boolean;
  config_error: string | null;
  consent_required: boolean;
  consented: boolean;
  consent_current: boolean;
  consented_at: string | null;
  consented_provider: string | null;
  consented_model: string | null;
  config_fingerprint: string;
  limits: AILimits;
}

export interface HistoryTurn {
  role: "user" | "assistant";
  content: string;
}

export interface ProviderInfo {
  name: string;
  model: string | null;
  local: boolean;
}

export interface PreviewConsent {
  required: boolean;
  consented: boolean;
  current: boolean;
  consented_at: string | null;
  config_fingerprint: string;
}

export interface PreviewEvidence {
  id: string;
  file_id: number;
  path: string;
  name: string;
  language: string | null;
  evidence_type: string;
  symbol_name: string | null;
  symbol_qualname: string | null;
  start_line: number;
  end_line: number;
  snippet: string;
  validation_status: string;
  index_generation: number;
}

export interface ExcludedEvidence {
  id: string;
  path: string;
  evidence_type: string;
  exclusion_reason: string;
  validation_status: string | null;
}

export interface PromptMessage {
  role: string;
  content: string;
}

export interface AIContextStats {
  generation: number;
  evidence_count: number;
  estimated_tokens: number;
  completeness: string;
  warnings: string[];
}

export interface AIIntent {
  name: string;
  reason: string;
}

export interface AIPreview {
  repo_id: number;
  question: string;
  intent: AIIntent;
  can_send: boolean;
  blocking_reasons: string[];
  provider: ProviderInfo;
  consent: PreviewConsent;
  evidence: PreviewEvidence[];
  excluded_evidence: ExcludedEvidence[];
  context: AIContextStats;
  messages: PromptMessage[];
  estimated_prompt_tokens: number;
  max_context_tokens: number;
  max_output_tokens: number;
  payload_hash: string;
  structural_facts: string[];
  limitations: string[];
  warnings: string[];
}

export interface AICitation {
  evidence_id: string;
  path: string;
  start_line: number;
  end_line: number;
  language: string | null;
  evidence_type: string | null;
  symbol: string | null;
}

export interface AIClaim {
  text: string;
  support: "supported" | "inferred";
  evidence_ids: string[];
  citations: AICitation[];
}

export interface AIConfidence {
  label: "high" | "medium" | "low" | "insufficient";
  reason: string;
}

export interface AIAnswer {
  direct_answer: string;
  explanation: string | null;
  claims: AIClaim[];
  confidence: AIConfidence;
  missing_evidence: string | null;
}

export interface AIUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated: boolean;
}

export interface AIAskResult {
  repo_id: number;
  question: string;
  intent: AIIntent;
  status: "answered" | "insufficient_evidence";
  generation: number;
  answer: AIAnswer;
  citations: AICitation[];
  evidence_ids: string[];
  context: AIContextStats;
  limitations: string[];
  warnings: string[];
  provider: ProviderInfo | null;
  usage: AIUsage | null;
  preview_hash: string;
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
  if (value === null) {
    return null;
  }
  return asString(value, what);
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

function parseProvider(value: unknown): ProviderInfo {
  const record = asRecord(value, "provider");
  return {
    name: asString(record.name, "provider name"),
    model: asNullableString(record.model, "provider model"),
    local: asBoolean(record.local, "provider local"),
  };
}

function parseLimits(value: unknown): AILimits {
  const record = asRecord(value, "limits");
  return {
    context_tokens: asNumber(record.context_tokens, "context tokens"),
    output_tokens: asNumber(record.output_tokens, "output tokens"),
    timeout_seconds: asNumber(record.timeout_seconds, "timeout"),
    max_retries: asNumber(record.max_retries, "retries"),
    temperature: asNumber(record.temperature, "temperature"),
  };
}

function parseStatus(value: unknown): AIStatus {
  const record = asRecord(value, "AI status");
  return {
    enabled: asBoolean(record.enabled, "AI enabled"),
    configured: asBoolean(record.configured, "AI configured"),
    provider: asString(record.provider, "AI provider"),
    model: asNullableString(record.model, "AI model"),
    local: asBoolean(record.local, "AI local"),
    config_error: asNullableString(record.config_error, "AI config error"),
    consent_required: asBoolean(record.consent_required, "consent required"),
    consented: asBoolean(record.consented, "consented"),
    consent_current: asBoolean(record.consent_current, "consent current"),
    consented_at: asNullableString(record.consented_at, "consented at"),
    consented_provider: asNullableString(record.consented_provider, "consented provider"),
    consented_model: asNullableString(record.consented_model, "consented model"),
    config_fingerprint: asString(record.config_fingerprint, "config fingerprint"),
    limits: parseLimits(record.limits),
  };
}

function parseEvidence(value: unknown): PreviewEvidence {
  const record = asRecord(value, "evidence");
  const validation = asRecord(record.validation, "evidence validation");
  return {
    id: asString(record.id, "evidence id"),
    file_id: asNumber(record.file_id, "evidence file id"),
    path: asString(record.path, "evidence path"),
    name: asString(record.name, "evidence name"),
    language: asNullableString(record.language, "evidence language"),
    evidence_type: asString(record.evidence_type, "evidence type"),
    symbol_name: asNullableString(record.symbol_name, "evidence symbol"),
    symbol_qualname: asNullableString(record.symbol_qualname, "evidence qualname"),
    start_line: asNumber(record.start_line, "evidence start line"),
    end_line: asNumber(record.end_line, "evidence end line"),
    snippet: asString(record.snippet, "evidence snippet"),
    validation_status: asString(validation.status, "evidence validation status"),
    index_generation: asNumber(record.index_generation, "evidence generation"),
  };
}

function parseExcluded(value: unknown): ExcludedEvidence {
  const record = asRecord(value, "excluded evidence");
  const validation = record.validation === null ? null : asRecord(record.validation, "excluded validation");
  return {
    id: asString(record.id, "excluded id"),
    path: asString(record.path, "excluded path"),
    evidence_type: asString(record.evidence_type, "excluded type"),
    exclusion_reason: asString(record.exclusion_reason, "exclusion reason"),
    validation_status: validation ? asString(validation.status, "excluded status") : null,
  };
}

function parseContext(value: unknown): AIContextStats {
  const record = asRecord(value, "AI context");
  return {
    generation: asNumber(record.generation, "context generation"),
    evidence_count: asNumber(record.evidence_count, "context evidence count"),
    estimated_tokens: asNumber(record.estimated_tokens, "context tokens"),
    completeness: asString(record.completeness, "context completeness"),
    warnings: asArray(record.warnings, "context warnings").map((item) =>
      asString(item, "context warning"),
    ),
  };
}

function parseIntent(value: unknown): AIIntent {
  const record = asRecord(value, "intent");
  return {
    name: asString(record.name, "intent name"),
    reason: asString(record.reason, "intent reason"),
  };
}

function parsePreview(value: unknown): AIPreview {
  const record = asRecord(value, "AI preview");
  const consent = asRecord(record.consent, "preview consent");
  return {
    repo_id: asNumber(record.repo_id, "preview repo id"),
    question: asString(record.question, "preview question"),
    intent: parseIntent(record.intent),
    can_send: asBoolean(record.can_send, "can send"),
    blocking_reasons: asArray(record.blocking_reasons, "blocking reasons").map((item) =>
      asString(item, "blocking reason"),
    ),
    provider: parseProvider(record.provider),
    consent: {
      required: asBoolean(consent.required, "consent required"),
      consented: asBoolean(consent.consented, "consent consented"),
      current: asBoolean(consent.current, "consent current"),
      consented_at: asNullableString(consent.consented_at, "consent timestamp"),
      config_fingerprint: asString(consent.config_fingerprint, "consent fingerprint"),
    },
    evidence: asArray(record.evidence, "preview evidence").map(parseEvidence),
    excluded_evidence: asArray(record.excluded_evidence, "excluded evidence").map(parseExcluded),
    context: parseContext(record.context),
    messages: asArray(record.messages, "prompt messages").map((item) => {
      const message = asRecord(item, "prompt message");
      return {
        role: asString(message.role, "prompt role"),
        content: asString(message.content, "prompt content"),
      };
    }),
    estimated_prompt_tokens: asNumber(record.estimated_prompt_tokens, "prompt tokens"),
    max_context_tokens: asNumber(record.max_context_tokens, "max context tokens"),
    max_output_tokens: asNumber(record.max_output_tokens, "max output tokens"),
    payload_hash: asString(record.payload_hash, "payload hash"),
    structural_facts: asArray(record.structural_facts, "structural facts").map((item) =>
      asString(item, "structural fact"),
    ),
    limitations: asArray(record.limitations, "limitations").map((item) =>
      asString(item, "limitation"),
    ),
    warnings: asArray(record.warnings, "warnings").map((item) => asString(item, "warning")),
  };
}

function parseCitation(value: unknown): AICitation {
  const record = asRecord(value, "citation");
  return {
    evidence_id: asString(record.evidence_id, "citation evidence id"),
    path: asString(record.path, "citation path"),
    start_line: asNumber(record.start_line, "citation start line"),
    end_line: asNumber(record.end_line, "citation end line"),
    language: asNullableString(record.language, "citation language"),
    evidence_type: asNullableString(record.evidence_type, "citation type"),
    symbol: asNullableString(record.symbol, "citation symbol"),
  };
}

function parseAnswer(value: unknown): AIAnswer {
  const record = asRecord(value, "AI answer");
  const confidence = asRecord(record.confidence, "confidence");
  return {
    direct_answer: asString(record.direct_answer, "direct answer"),
    explanation: asNullableString(record.explanation, "explanation"),
    claims: asArray(record.claims, "claims").map((item) => {
      const claim = asRecord(item, "claim");
      const support = asString(claim.support, "claim support");
      if (support !== "supported" && support !== "inferred") {
        throw new ApiError("The API returned an invalid claim support value.");
      }
      return {
        text: asString(claim.text, "claim text"),
        support,
        evidence_ids: asArray(claim.evidence_ids, "claim evidence ids").map((id) =>
          asString(id, "claim evidence id"),
        ),
        citations: asArray(claim.citations, "claim citations").map(parseCitation),
      };
    }),
    confidence: {
      label: asString(confidence.label, "confidence label") as AIConfidence["label"],
      reason: asString(confidence.reason, "confidence reason"),
    },
    missing_evidence: asNullableString(record.missing_evidence, "missing evidence"),
  };
}

function parseAsk(value: unknown): AIAskResult {
  const record = asRecord(value, "AI answer");
  const status = asString(record.status, "answer status");
  if (status !== "answered" && status !== "insufficient_evidence") {
    throw new ApiError("The API returned an invalid answer status.");
  }
  return {
    repo_id: asNumber(record.repo_id, "answer repo id"),
    question: asString(record.question, "answer question"),
    intent: parseIntent(record.intent),
    status,
    generation: asNumber(record.generation, "answer generation"),
    answer: parseAnswer(record.answer),
    citations: asArray(record.citations, "answer citations").map(parseCitation),
    evidence_ids: asArray(record.evidence_ids, "answer evidence ids").map((id) =>
      asString(id, "answer evidence id"),
    ),
    context: parseContext(record.context),
    limitations: asArray(record.limitations, "answer limitations").map((item) =>
      asString(item, "answer limitation"),
    ),
    warnings: asArray(record.warnings, "answer warnings").map((item) =>
      asString(item, "answer warning"),
    ),
    provider: record.provider === null ? null : parseProvider(record.provider),
    usage:
      record.usage === null
        ? null
        : (() => {
            const usage = asRecord(record.usage, "usage");
            return {
              prompt_tokens: asNumber(usage.prompt_tokens, "prompt tokens"),
              completion_tokens: asNumber(usage.completion_tokens, "completion tokens"),
              total_tokens: asNumber(usage.total_tokens, "total tokens"),
              estimated: asBoolean(usage.estimated, "usage estimated"),
            };
          })(),
    preview_hash: asString(record.preview_hash, "answer preview hash"),
  };
}

export async function getAIStatus(repoId: number): Promise<AIStatus> {
  return parseStatus(await apiFetch<unknown>(`/api/v1/repos/${repoId}/ai/status`));
}

export async function grantAIConsent(repoId: number, configFingerprint: string): Promise<AIStatus> {
  return parseStatus(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/ai/consent`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        config_fingerprint: configFingerprint,
        acknowledge_source_transmission: true,
      }),
    }),
  );
}

export async function revokeAIConsent(repoId: number): Promise<AIStatus> {
  return parseStatus(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/ai/consent`, { method: "DELETE" }),
  );
}

export async function previewAIRequest(
  repoId: number,
  question: string,
  history: HistoryTurn[],
): Promise<AIPreview> {
  return parsePreview(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/ai/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, history }),
      timeoutMs: 20_000,
    }),
  );
}

export async function askAI(
  repoId: number,
  question: string,
  history: HistoryTurn[],
  previewHash?: string,
): Promise<AIAskResult> {
  return parseAsk(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/ai/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        history,
        ...(previewHash ? { preview_hash: previewHash } : {}),
      }),
      timeoutMs: 90_000,
    }),
  );
}

export function friendlyAIError(code: string | undefined, message: string): string {
  switch (code) {
    case "ai_disabled":
      return "AI is disabled. Enable it in apps/api/.env and restart the API.";
    case "ai_not_configured":
      return "The AI provider is not configured correctly.";
    case "ai_consent_required":
      return "Review this repository's context and grant consent before sending source.";
    case "ai_busy":
    case "provider_rate_limited":
      return "The provider is busy or rate limited. Wait a moment and try again.";
    case "provider_timeout":
      return "The provider timed out. Try a narrower question or retry.";
    case "provider_authentication_failed":
      return "The provider rejected its configured credentials.";
    case "provider_unavailable":
      return "The provider is unavailable. Check the endpoint or try again later.";
    case "provider_invalid_response":
      return "The provider returned an unusable response. Try again.";
    case "provider_request_rejected":
      return "The provider rejected this request.";
    case "stale_evidence":
    case "preview_stale":
      return "Repository evidence changed. Review the context and try again.";
    case "context_too_large":
      return "The question needs more context than the configured budget allows.";
    case "question_contains_secret":
      return "The question appears to contain a credential and was blocked.";
    default:
      return message;
  }
}
