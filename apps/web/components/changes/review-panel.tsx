"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { friendlyAIError, grantAIConsent } from "@/lib/api/ai";
import { ApiError } from "@/lib/api/client";
import type { GitStatus } from "@/lib/api/git";
import {
  executeReview,
  fetchReviewReport,
  getReviewStatus,
  previewReview,
  type FindingSeverity,
  type ReviewFinding,
  type ReviewPreview,
  type ReviewReportFormat,
  type ReviewResult,
  type ReviewScope,
  type ReviewStatusResponse,
} from "@/lib/api/review";
import { errorMessage, formatCount } from "@/lib/format";
import { cn } from "@/lib/utils/cn";

const SEVERITY_ORDER: FindingSeverity[] = ["critical", "high", "medium", "low", "info"];
const SEVERITY_LABEL: Record<FindingSeverity, string> = {
  critical: "Critical",
  high: "High",
  medium: "Medium",
  low: "Low",
  info: "Info",
};
const SEVERITY_TONE: Record<FindingSeverity, "danger" | "warn" | "accent" | "neutral"> = {
  critical: "danger",
  high: "danger",
  medium: "warn",
  low: "accent",
  info: "neutral",
};
const STATUS_TONE: Record<string, "danger" | "warn" | "neutral"> = {
  confirmed: "danger",
  potential: "warn",
  recommendation: "neutral",
};

function friendlyError(caught: unknown): string {
  return caught instanceof ApiError
    ? friendlyAIError(caught.code, caught.message)
    : errorMessage(caught);
}

function sourceHref(
  repoId: number,
  path: string,
  start?: number | null,
  end?: number | null,
): string {
  const params = new URLSearchParams({ repo: String(repoId), path });
  if (start) params.set("line", String(start));
  if (end) params.set("endLine", String(end));
  return `/explorer?${params.toString()}`;
}

function blockingCopy(code: string): string {
  const copy: Record<string, string> = {
    ai_disabled: "AI is disabled in the server environment.",
    ai_not_configured: "The AI provider configuration is incomplete or invalid.",
    ai_consent_required: "Explicit source-transmission consent is required.",
    no_changes_in_scope: "There are no changes in the selected review scope.",
    insufficient_evidence: "No reviewable evidence was available.",
    insufficient_changed_evidence: "Changed source is unavailable or excluded; review cannot be grounded.",
    context_too_large: "The review context exceeds the configured token budget.",
  };
  return copy[code] ?? code.replaceAll("_", " ");
}

function ScopeSelect({
  value,
  onChange,
  disabled,
}: {
  value: ReviewScope;
  onChange: (scope: ReviewScope) => void;
  disabled?: boolean;
}) {
  return (
    <label className="flex items-center gap-1.5 text-[11px] text-ink-faint">
      <span className="shrink-0">Scope</span>
      <select
        value={value}
        onChange={(event) => onChange(event.target.value as ReviewScope)}
        aria-label="Review scope"
        disabled={disabled}
        className="h-8 rounded-lg border border-line bg-surface px-2 text-[11px] text-ink focus:border-accent/60 focus:outline-none disabled:opacity-50"
      >
        <option value="working">Combined working tree</option>
        <option value="staged">Staged only</option>
        <option value="unstaged">Unstaged / untracked</option>
      </select>
    </label>
  );
}

function ReviewPreviewDialog({
  preview,
  running,
  error,
  onCancel,
  onConfirm,
}: {
  preview: ReviewPreview;
  running: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: (acknowledged: boolean) => void;
}) {
  const [acknowledged, setAcknowledged] = useState(false);
  const needsConsent = !preview.consent.current;
  const hardBlocking = preview.blocking_reasons.filter(
    (reason) => reason !== "ai_consent_required",
  );
  const canSend = hardBlocking.length === 0 && (!needsConsent || acknowledged);
  const evidence = preview.evidence.slice(0, 12);
  const excluded = preview.excluded_evidence.slice(0, 10);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !running) onCancel();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onCancel, running]);

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/70 p-4 sm:items-center">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Review AI review request"
        className="my-4 w-full max-w-5xl rounded-panel border border-line bg-surface shadow-2xl"
      >
        <div className="flex items-start gap-3 border-b border-line px-5 py-4">
          <span className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-line bg-surface-raised text-accent">
            <Icon name="shield" className="size-4" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-medium text-ink">Review before sending</h2>
            <p className="mt-1 text-[11px] leading-5 text-ink-faint">
              The exact evidence and prompt below are the only repository source sent to the provider.
              Nothing is transmitted during preview. Confirm only after reviewing the payload.
            </p>
          </div>
          <button
            type="button"
            onClick={onCancel}
            disabled={running}
            aria-label="Close review preview"
            className="flex size-8 items-center justify-center rounded-lg text-ink-faint hover:bg-surface-hover hover:text-ink disabled:opacity-40"
          >
            <Icon name="close" className="size-4" />
          </button>
        </div>

        <div className="max-h-[72vh] space-y-4 overflow-y-auto px-5 py-4">
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <Badge tone={preview.provider.local ? "ok" : "warn"}>
              {preview.provider.local ? "Local provider" : "Remote provider"}
            </Badge>
            <span className="text-ink-muted">
              {preview.provider.name}/{preview.provider.model ?? "no model"}
            </span>
            <Badge tone={preview.freshness.state === "current" ? "ok" : "warn"}>
              index {preview.freshness.state.replaceAll("_", " ")}
            </Badge>
            <span className="text-ink-faint">
              {formatCount(preview.estimated_prompt_tokens)} / {formatCount(preview.max_context_tokens)}{" "}
              context tokens
            </span>
            <span className="text-ink-faint">
              {preview.evidence.length} evidence · {preview.changed_files.length} files
            </span>
          </div>

          <div className="grid gap-3 sm:grid-cols-4">
            {[
              ["Changed files", preview.summary.changed_file_count],
              ["Changed symbols", preview.summary.changed_symbol_count],
              ["Direct dependents", preview.summary.direct_dependents],
              ["Suggested tests", preview.summary.suggested_tests],
            ].map(([label, value]) => (
              <div key={String(label)} className="rounded-lg border border-line bg-canvas/40 p-2.5">
                <p className="text-[9px] uppercase tracking-wide text-ink-faint">{label}</p>
                <p className="mt-1 font-mono text-xs text-ink">{formatCount(Number(value))}</p>
              </div>
            ))}
          </div>

          {preview.warnings.length > 0 ? (
            <div className="rounded-lg border border-warn/25 bg-warn/10 p-3 text-[11px] leading-5 text-warn">
              <p className="font-medium">Review context warnings</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {preview.warnings.map((warning, index) => (
                  <li key={`${index}:${warning}`}>{warning}</li>
                ))}
              </ul>
            </div>
          ) : null}

          {hardBlocking.length > 0 ? (
            <div className="rounded-lg border border-danger/25 bg-danger/10 p-3 text-[11px] text-danger">
              <p className="font-medium">This review cannot be sent yet.</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {hardBlocking.map((reason) => (
                  <li key={reason}>{blockingCopy(reason)}</li>
                ))}
              </ul>
            </div>
          ) : null}

          <div>
            <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">
              Changed source and related evidence
            </p>
            <div className="mt-2 space-y-2">
              {evidence.map((item) => (
                <div key={item.id} className="rounded-lg border border-line bg-canvas/40 p-2.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone="neutral">{item.evidence_type}</Badge>
                    <Badge tone="neutral">{item.relation}</Badge>
                    <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-ink" title={item.path}>
                      {item.path}
                    </span>
                    <span className="font-mono text-[10px] text-ink-faint">
                      {item.revision === "HEAD" ? "HEAD " : ""}
                      {item.start_line}-{item.end_line}
                    </span>
                  </div>
                  {item.symbol_name ? (
                    <p className="mt-1 text-[10px] text-ink-faint">{item.symbol_name}</p>
                  ) : null}
                  <pre className="mt-2 max-h-40 overflow-auto rounded border border-line bg-canvas p-2 font-mono text-[10px] leading-4 text-ink-muted">
                    {item.snippet}
                  </pre>
                </div>
              ))}
              {evidence.length === 0 ? (
                <p className="rounded-lg border border-line px-3 py-4 text-[11px] text-ink-faint">
                  No reviewable source evidence is available for this scope.
                </p>
              ) : null}
            </div>
          </div>

          {excluded.length > 0 ? (
            <details className="rounded-lg border border-line bg-canvas/40 p-2.5">
              <summary className="cursor-pointer text-[11px] text-ink-muted">
                Excluded evidence ({preview.excluded_evidence.length})
              </summary>
              <ul className="mt-2 space-y-1">
                {excluded.map((item) => (
                  <li key={`${item.path}:${item.reason}`} className="text-[10px] leading-4">
                    <span className="font-mono text-ink-muted">{item.path}</span>{" "}
                    <span className="text-ink-faint">— {item.reason.replaceAll("_", " ")}</span>
                  </li>
                ))}
              </ul>
            </details>
          ) : null}

          <details className="rounded-lg border border-line bg-canvas/40 p-2.5">
            <summary className="cursor-pointer text-[11px] text-ink-muted">
              Exact provider payload ({preview.messages.length} messages)
            </summary>
            <div className="mt-2 space-y-2">
              {preview.messages.map((message, index) => (
                <div key={index}>
                  <p className="text-[9px] uppercase tracking-wide text-ink-faint">{message.role}</p>
                  <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap rounded border border-line bg-canvas p-2 font-mono text-[10px] leading-4 text-ink-muted">
                    {message.content}
                  </pre>
                </div>
              ))}
            </div>
          </details>

          <details className="rounded-lg border border-line bg-canvas/40 p-2.5">
            <summary className="cursor-pointer text-[11px] text-ink-muted">
              Backend facts and limitations
            </summary>
            <ul className="mt-2 list-disc space-y-1 pl-4 text-[10px] leading-4 text-ink-faint">
              {preview.structural_facts.map((fact, index) => (
                <li key={`${index}:${fact}`}>{fact}</li>
              ))}
              {preview.limitations.map((limitation, index) => (
                <li key={`${index}:${limitation}`}>{limitation}</li>
              ))}
            </ul>
          </details>

          {needsConsent ? (
            <label className="flex gap-2 rounded-lg border border-accent/25 bg-accent/5 p-3 text-[11px] leading-5 text-ink-muted">
              <input
                type="checkbox"
                checked={acknowledged}
                onChange={(event) => setAcknowledged(event.target.checked)}
                className="mt-0.5 size-3.5 accent-[#7c9cff]"
              />
              <span>
                I understand that the evidence above will be sent to the configured
                {preview.provider.local ? " local" : " remote"} provider for this review.
              </span>
            </label>
          ) : (
            <p className="flex items-center gap-1.5 text-[10px] text-ok">
              <Icon name="check" className="size-3" />
              Consent is current for this provider configuration.
            </p>
          )}

          {error ? (
            <p role="alert" className="rounded-lg border border-danger/30 bg-danger/10 p-2.5 text-[11px] text-danger">
              {error}
            </p>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line px-5 py-3">
          <Button variant="ghost" onClick={onCancel} disabled={running}>
            Cancel
          </Button>
          <Button onClick={() => onConfirm(acknowledged)} disabled={!canSend || running}>
            <Icon name="sparkles" className="size-3.5" />
            {running ? "Reviewing…" : needsConsent ? "Consent and review" : "Send review"}
          </Button>
        </div>
      </div>
    </div>
  );
}

function FindingCard({ finding, repoId }: { finding: ReviewFinding; repoId: number }) {
  return (
    <li className="rounded-lg border border-line bg-canvas/40 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={SEVERITY_TONE[finding.severity]}>{finding.severity}</Badge>
        <Badge tone={STATUS_TONE[finding.status] ?? "neutral"}>{finding.status}</Badge>
        <Badge tone="neutral">{finding.category.replaceAll("_", " ")}</Badge>
        <Badge tone="neutral">{finding.confidence} confidence</Badge>
        <span className="ml-auto font-mono text-[9px] text-ink-faint">{finding.id}</span>
      </div>
      <h4 className="mt-2 text-[13px] font-medium text-ink">{finding.title}</h4>
      <p className="mt-1 text-[11px] leading-5 text-ink-muted">{finding.explanation}</p>
      {finding.why_it_matters ? (
        <p className="mt-1.5 text-[10px] leading-4 text-warn">
          <span className="font-medium">Why it matters:</span> {finding.why_it_matters}
        </p>
      ) : null}
      {finding.remediation ? (
        <p className="mt-1.5 text-[10px] leading-4 text-ink-muted">
          <span className="font-medium text-ink">Remediation:</span> {finding.remediation}
        </p>
      ) : null}

      {finding.citations.length > 0 ? (
        <div className="mt-2 space-y-1">
          {finding.citations.map((citation) => (
            <div
              key={`${finding.id}:${citation.evidence_id}`}
              className="flex flex-wrap items-center gap-1.5 rounded border border-line bg-surface/60 px-2 py-1"
            >
              <Icon name="file" className="size-3 text-ink-faint" />
              <span className="min-w-0 flex-1 break-all font-mono text-[9px] text-ink-muted">
                {citation.path}
              </span>
              <span className="font-mono text-[9px] text-ink-faint">
                {citation.revision === "HEAD" ? "HEAD " : ""}
                {citation.start_line}-{citation.end_line}
              </span>
              {citation.revision !== "HEAD" ? (
                <Link
                  href={sourceHref(repoId, citation.path, citation.start_line, citation.end_line)}
                  className="text-[9px] text-accent hover:text-accent-strong"
                >
                  open
                </Link>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}
      <p className="mt-2 break-all font-mono text-[8px] text-ink-faint">
        evidence: {finding.evidence_ids.join(", ")}
      </p>
    </li>
  );
}

function reviewStorageKey(repoId: number): string {
  return `repoatlas.review-result.${repoId}`;
}

function statusFingerprint(status: GitStatus | null): string {
  if (!status) return "unavailable";
  return JSON.stringify({
    head: status.head,
    branch: status.branch,
    dirty: status.dirty,
    staged: status.staged_count,
    unstaged: status.unstaged_count,
    untracked: status.untracked_count,
    conflicted: status.conflicted_count,
  });
}

function loadStoredReview(
  repoId: number,
): { result: ReviewResult; fingerprint: string; scope: ReviewScope } | null {
  try {
    const raw = sessionStorage.getItem(reviewStorageKey(repoId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as {
      result?: ReviewResult;
      fingerprint?: string;
      scope?: ReviewScope;
    };
    if (!parsed.result || typeof parsed.fingerprint !== "string") return null;
    return {
      result: parsed.result,
      fingerprint: parsed.fingerprint,
      scope: parsed.scope === "staged" || parsed.scope === "unstaged" ? parsed.scope : "working",
    };
  } catch {
    return null;
  }
}

function storeReview(
  repoId: number,
  result: ReviewResult,
  fingerprint: string,
  scope: ReviewScope,
): void {
  try {
    sessionStorage.setItem(
      reviewStorageKey(repoId),
      JSON.stringify({ result, fingerprint, scope }),
    );
  } catch {
    // Session storage can be unavailable; the live result still works.
  }
}

export function clearStoredReview(repoId: number): void {
  try {
    sessionStorage.removeItem(reviewStorageKey(repoId));
  } catch {
    // Ignore unavailable session storage.
  }
}

export function ReviewPanel({
  repoId,
  status,
  dataVersion = 0,
}: {
  repoId: number | null;
  status: GitStatus | null;
  dataVersion?: number;
}) {
  const [reviewStatus, setReviewStatus] = useState<ReviewStatusResponse | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [scope, setScope] = useState<ReviewScope>("working");
  const [preview, setPreview] = useState<ReviewPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const [result, setResult] = useState<ReviewResult | null>(null);
  const [resultVersion, setResultVersion] = useState<number | null>(null);
  const [restoredFingerprint, setRestoredFingerprint] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<ReviewReportFormat | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const request = useRef(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      if (repoId === null) {
        setResult(null);
        setResultVersion(null);
        setRestoredFingerprint(null);
        return;
      }
      const stored = loadStoredReview(repoId);
      if (stored) {
        setResult(stored.result);
        setResultVersion(null);
        setRestoredFingerprint(stored.fingerprint);
        setScope(stored.scope);
      } else {
        setResult(null);
        setResultVersion(null);
        setRestoredFingerprint(null);
      }
    }, 0);
    return () => clearTimeout(timer);
  }, [repoId]);

  useEffect(() => {
    if (repoId === null) return;
    let cancelled = false;
    getReviewStatus(repoId).then(
      (value) => {
        if (!cancelled) {
          setReviewStatus(value);
          setStatusError(null);
        }
      },
      (caught: unknown) => {
        if (!cancelled) {
          setReviewStatus(null);
          setStatusError(friendlyError(caught));
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [repoId]);

  const openPreview = useCallback(async () => {
    if (repoId === null || !status?.available) return;
    const current = request.current + 1;
    request.current = current;
    setPreviewLoading(true);
    setError(null);
    try {
      const value = await previewReview(repoId, scope);
      if (request.current === current) setPreview(value);
    } catch (caught) {
      if (request.current === current) setError(friendlyError(caught));
    } finally {
      if (request.current === current) setPreviewLoading(false);
    }
  }, [repoId, scope, status?.available]);

  const confirmReview = useCallback(
    async (acknowledged: boolean) => {
      if (!preview || repoId === null || reviewing) return;
      setReviewing(true);
      setError(null);
      try {
        if (!preview.consent.current) {
          if (!acknowledged) {
            setError("Confirm the consent acknowledgement before sending source.");
            return;
          }
          await grantAIConsent(repoId, preview.consent.config_fingerprint);
          setReviewStatus(await getReviewStatus(repoId));
        }
        const value = await executeReview(repoId, scope, preview.payload_hash);
        setResult(value);
        setResultVersion(dataVersion);
        setRestoredFingerprint(null);
        storeReview(repoId, value, statusFingerprint(status), scope);
        setPreview(null);
      } catch (caught) {
        setError(friendlyError(caught));
      } finally {
        setReviewing(false);
      }
    },
    [dataVersion, preview, repoId, reviewing, scope, status],
  );

  const currentFingerprint = useMemo(() => statusFingerprint(status), [status]);
  const resultIsStale =
    result !== null &&
    ((resultVersion !== null && resultVersion !== dataVersion) ||
      (restoredFingerprint !== null && restoredFingerprint !== currentFingerprint));

  const grouped = useMemo(() => {
    const groups = new Map<FindingSeverity, ReviewFinding[]>();
    for (const finding of result?.findings ?? []) {
      const list = groups.get(finding.severity) ?? [];
      list.push(finding);
      groups.set(finding.severity, list);
    }
    return SEVERITY_ORDER.map((severity) => ({
      severity,
      findings: groups.get(severity) ?? [],
    })).filter((group) => group.findings.length > 0);
  }, [result]);

  const exportReport = useCallback(
    async (format: ReviewReportFormat) => {
      if (!repoId || !result?.report_id || exporting) return;
      setExporting(format);
      setExportError(null);
      try {
        const report = await fetchReviewReport(repoId, result.report_id, format);
        const blob = new Blob([report.content], { type: report.mediaType || "text/plain" });
        if (typeof URL.createObjectURL !== "function") {
          throw new Error("This browser cannot create a report download.");
        }
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = report.filename;
        anchor.rel = "noreferrer";
        anchor.click();
        URL.revokeObjectURL(url);
      } catch (caught) {
        setExportError(friendlyError(caught));
      } finally {
        setExporting(null);
      }
    },
    [exporting, repoId, result],
  );

  if (repoId === null || !status?.available) {
    return null;
  }

  const disabled = reviewStatus ? !reviewStatus.review.can_review && !reviewStatus.consent.required : false;

  return (
    <Panel className="overflow-hidden">
      <div className="flex flex-wrap items-start gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-medium text-ink">AI code review</h2>
            <Badge tone="accent">grounded</Badge>
            {result ? (
              <Badge tone={result.status === "reviewed" ? "ok" : "warn"}>
                {result.status.replaceAll("_", " ")}
              </Badge>
            ) : null}
          </div>
          <p className="mt-0.5 text-[10px] text-ink-faint">
            Review changed source with repository evidence. Preview is local; provider transmission requires
            explicit consent. Findings are validated against backend evidence IDs.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <ScopeSelect
            value={scope}
            onChange={(next) => {
              setScope(next);
              setResult(null);
            }}
            disabled={previewLoading || reviewing}
          />
          <Button
            size="sm"
            onClick={() => void openPreview()}
            disabled={previewLoading || reviewing || disabled}
          >
            <Icon name="sparkles" className="size-3.5" />
            {previewLoading ? "Building preview…" : "Review changes"}
          </Button>
        </div>
      </div>

      {statusError ? (
        <p role="alert" className="border-b border-danger/25 bg-danger/10 px-4 py-2.5 text-xs text-danger">
          {statusError}
        </p>
      ) : null}
      {error && !preview ? (
        <p role="alert" className="border-b border-danger/25 bg-danger/10 px-4 py-2.5 text-xs text-danger">
          {error}
        </p>
      ) : null}

      {reviewStatus ? (
        <div
          className={cn(
            "flex flex-wrap items-center gap-2 border-b border-line px-4 py-2 text-[10px]",
            reviewStatus.review.can_review
              ? "bg-ok/5 text-ok"
              : reviewStatus.consent.required
                ? "bg-warn/10 text-warn"
                : "bg-surface-raised text-ink-muted",
          )}
        >
          <Icon name={reviewStatus.review.can_review ? "check" : "alert"} className="size-3" />
          <span className="min-w-0 flex-1">
            {reviewStatus.review.can_review
              ? `Ready with ${reviewStatus.ai.provider}/${reviewStatus.ai.model ?? "no model"} · consent current`
              : reviewStatus.review.blocking_reasons.map(blockingCopy).join(" ")}
          </span>
          <span className="font-mono text-[9px] opacity-80">
            generation {reviewStatus.index.generation}
          </span>
        </div>
      ) : null}

      {!result ? (
        <div className="p-4">
          {previewLoading ? (
            <div className="space-y-3">
              <Skeleton className="h-20 w-full" />
              <Skeleton className="h-40 w-full" />
            </div>
          ) : (
            <EmptyState
              icon={<Icon name="shield" className="size-5" />}
              title="No review yet"
              description="Choose a scope, preview the exact evidence and provider payload, then explicitly confirm before a review is sent."
              action={
                <Button onClick={() => void openPreview()} disabled={previewLoading || disabled}>
                  <Icon name="sparkles" className="size-3.5" />
                  Review changes
                </Button>
              }
            />
          )}
        </div>
      ) : (
        <div className="space-y-4 p-4">
          {resultIsStale ? (
            <div
              role="status"
              className="flex flex-wrap items-center gap-2 rounded-panel border border-warn/30 bg-warn/10 px-3.5 py-2.5 text-[11px] text-warn"
            >
              <Icon name="alert" className="size-3.5 shrink-0" />
              <span className="min-w-0 flex-1">
                Git changes were refreshed after this review. The findings and report below are
                historical; review the current changes again before relying on them.
              </span>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void openPreview()}
                disabled={previewLoading || reviewing}
              >
                <Icon name="refresh" className="size-3.5" />
                Review current changes
              </Button>
            </div>
          ) : null}
          <div
            role="status"
            className={cn(
              "flex flex-wrap items-center gap-2 rounded-panel border px-3.5 py-2.5 text-[11px]",
              result.freshness.state === "current"
                ? "border-ok/25 bg-ok/10 text-ok"
                : "border-warn/25 bg-warn/10 text-warn",
            )}
          >
            <Badge tone={result.freshness.state === "current" ? "ok" : "warn"}>
              index {result.freshness.state.replaceAll("_", " ")}
            </Badge>
            <span className="min-w-0 flex-1">
              {result.status === "reviewed"
                ? `${result.summary.total} evidence-backed finding(s) returned.`
                : result.status === "no_findings"
                  ? "No evidence-backed findings were returned."
                  : "The provider returned insufficient or malformed review output."}
            </span>
            <span className="text-[9px] opacity-80">
              {result.provider.name}/{result.provider.model ?? "no model"}
            </span>
          </div>

          {result.findings.length > 0 ? (
            <div className="space-y-4">
              <div className="grid gap-2 sm:grid-cols-3 xl:grid-cols-6">
                {SEVERITY_ORDER.map((severity) => (
                  <div key={severity} className="rounded-lg border border-line bg-canvas/40 p-2.5">
                    <p className="text-[9px] uppercase tracking-wide text-ink-faint">
                      {SEVERITY_LABEL[severity]}
                    </p>
                    <p className="mt-1 font-mono text-sm text-ink">
                      {result.summary.by_severity[severity] ?? 0}
                    </p>
                  </div>
                ))}
              </div>
              {grouped.map((group) => (
                <section key={group.severity}>
                  <h3 className="mb-2 flex items-center gap-2 text-sm font-medium text-ink">
                    {SEVERITY_LABEL[group.severity]}
                    <Badge tone={SEVERITY_TONE[group.severity]}>{group.findings.length}</Badge>
                  </h3>
                  <ul className="space-y-2">
                    {group.findings.map((finding) => (
                      <FindingCard key={finding.id} finding={finding} repoId={repoId} />
                    ))}
                  </ul>
                </section>
              ))}
            </div>
          ) : (
            <p className="rounded-lg border border-line px-3 py-4 text-[11px] text-ink-faint">
              {result.status === "no_findings"
                ? "The provider returned no finding supported by the supplied evidence."
                : result.missing_context ??
                  "No validated findings were returned. Re-run after re-indexing or with a different scope."}
            </p>
          )}

          {result.warnings.length > 0 || result.limitations.length > 0 ? (
            <details className="rounded-lg border border-line bg-canvas/40 px-3 py-2 text-[10px] text-ink-muted">
              <summary className="cursor-pointer text-ink-faint">Warnings and limitations</summary>
              <ul className="mt-2 list-disc space-y-1 pl-4 leading-4">
                {[...result.warnings, ...result.limitations].map((item, index) => (
                  <li key={`${index}:${item}`}>{item}</li>
                ))}
              </ul>
            </details>
          ) : null}

          <div className="flex flex-wrap items-center gap-3 text-[10px]">
            <Link
              href={`/architecture?repo=${repoId}`}
              className="inline-flex items-center gap-1 text-accent hover:text-accent-strong"
            >
              <Icon name="graph" className="size-3" />
              Architecture map
            </Link>
            <Link
              href={`/impact?repo=${repoId}`}
              className="inline-flex items-center gap-1 text-ink-muted hover:text-ink"
            >
              <Icon name="branch" className="size-3" />
              Impact workspace
            </Link>
            <Button variant="ghost" size="sm" onClick={() => void openPreview()}>
              <Icon name="refresh" className="size-3.5" />
              Review again
            </Button>
          </div>

          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-canvas/40 px-3 py-2">
            <span className="text-[10px] font-medium text-ink-muted">Export validated report</span>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void exportReport("markdown")}
              disabled={!result.report_id || exporting !== null}
            >
              <Icon name="file" className="size-3.5" />
              {exporting === "markdown" ? "Preparing…" : "Export Markdown"}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void exportReport("json")}
              disabled={!result.report_id || exporting !== null}
            >
              <Icon name="code" className="size-3.5" />
              {exporting === "json" ? "Preparing…" : "Export JSON"}
            </Button>
            {!result.report_id ? (
              <span className="text-[9px] text-ink-faint">
                Export is available only for validated reviews.
              </span>
            ) : (
              <span className="font-mono text-[9px] text-ink-faint">{result.report_id}</span>
            )}
            {exportError ? (
              <span role="alert" className="text-[10px] text-danger">
                {exportError}
              </span>
            ) : null}
          </div>
        </div>
      )}

      {preview ? (
        <ReviewPreviewDialog
          preview={preview}
          running={reviewing}
          error={error}
          onCancel={() => {
            if (!reviewing) setPreview(null);
          }}
          onConfirm={(acknowledged) => void confirmReview(acknowledged)}
        />
      ) : null}
    </Panel>
  );
}
