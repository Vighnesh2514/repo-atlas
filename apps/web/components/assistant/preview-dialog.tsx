"use client";

import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import type { AIPreview, AIStatus } from "@/lib/api/ai";
import { formatCount } from "@/lib/format";

const BLOCKING_COPY: Record<string, string> = {
  ai_disabled: "AI is disabled by the server environment.",
  ai_not_configured: "The AI provider configuration is incomplete or invalid.",
  ai_consent_required: "Review and grant consent before repository source is sent.",
  insufficient_evidence: "No validated source evidence matched this question.",
  context_too_large: "The selected context exceeds the configured token budget.",
};

function blockingText(code: string): string {
  return BLOCKING_COPY[code] ?? code.replaceAll("_", " ");
}

export function PreviewDialog({
  preview,
  status,
  asking,
  error,
  onCancel,
  onConfirm,
}: {
  preview: AIPreview;
  status: AIStatus;
  asking: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: (acknowledged: boolean) => void;
}) {
  const [acknowledged, setAcknowledged] = useState(false);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !asking) {
        onCancel();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [asking, onCancel]);

  const needsConsent = !preview.consent.current;
  // Consent is an action the user can take in this dialog, so it is not a hard
  // block: the other reasons (disabled, unconfigured, no evidence, too large)
  // cannot be resolved by confirming here.
  const hardBlocking = preview.blocking_reasons.filter(
    (reason) => reason !== "ai_consent_required",
  );
  const canSend = hardBlocking.length === 0 && (!needsConsent || acknowledged);
  const evidence = preview.evidence.slice(0, 12);
  const excluded = preview.excluded_evidence.slice(0, 10);

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/70 p-4 sm:items-center">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Review AI request"
        className="my-4 w-full max-w-4xl rounded-panel border border-line bg-surface shadow-2xl"
      >
        <div className="flex items-start gap-3 border-b border-line px-5 py-4">
          <span className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-line bg-surface-raised text-accent">
            <Icon name="shield" className="size-4" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-medium text-ink">Review before sending</h2>
            <p className="mt-1 text-[11px] leading-5 text-ink-faint">
              The exact evidence below is the only repository source sent to the provider. Nothing is sent
              until you confirm.
            </p>
          </div>
          <button
            type="button"
            onClick={onCancel}
            disabled={asking}
            aria-label="Close preview"
            className="flex size-8 items-center justify-center rounded-lg text-ink-faint hover:bg-surface-hover hover:text-ink disabled:opacity-40"
          >
            <Icon name="close" className="size-4" />
          </button>
        </div>

        <div className="max-h-[70vh] space-y-4 overflow-y-auto px-5 py-4">
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <Badge tone={preview.provider.local ? "ok" : "warn"}>
              {preview.provider.local ? "Local provider" : "Remote provider"}
            </Badge>
            <span className="text-ink-muted">
              {preview.provider.name}/{preview.provider.model ?? "no model"}
            </span>
            <span className="text-ink-faint">
              {formatCount(preview.estimated_prompt_tokens)} / {formatCount(preview.max_context_tokens)}{" "}
              context tokens
            </span>
            <span className="text-ink-faint">{preview.evidence.length} evidence items</span>
          </div>

          <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-lg border border-line bg-canvas/40 p-2.5">
              <p className="text-[9px] uppercase tracking-wide text-ink-faint">Repository generation</p>
              <p className="mt-1 font-mono text-xs text-ink">{preview.context.generation}</p>
            </div>
            <div className="rounded-lg border border-line bg-canvas/40 p-2.5">
              <p className="text-[9px] uppercase tracking-wide text-ink-faint">Context completeness</p>
              <p className="mt-1 text-xs text-ink">{preview.context.completeness}</p>
            </div>
            <div className="rounded-lg border border-line bg-canvas/40 p-2.5">
              <p className="text-[9px] uppercase tracking-wide text-ink-faint">Output budget</p>
              <p className="mt-1 font-mono text-xs text-ink">{preview.max_output_tokens} tokens</p>
            </div>
          </div>

          {hardBlocking.length > 0 ? (
            <div className="rounded-lg border border-warn/25 bg-warn/10 p-3 text-[12px] text-warn">
              <p className="font-medium">This request cannot be sent yet.</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11px]">
                {hardBlocking.map((reason) => (
                  <li key={reason}>{blockingText(reason)}</li>
                ))}
              </ul>
            </div>
          ) : null}

          <div>
            <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">
              Source evidence
            </p>
            <div className="mt-2 space-y-2">
              {evidence.map((item) => (
                <div key={item.id} className="rounded-lg border border-line bg-canvas/40 p-2.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone="neutral">{item.evidence_type}</Badge>
                    <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-ink" title={item.path}>
                      {item.path}
                    </span>
                    <span className="font-mono text-[10px] text-ink-faint">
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
            </div>
          </div>

          {excluded.length > 0 ? (
            <details className="rounded-lg border border-line bg-canvas/40 p-2.5">
              <summary className="cursor-pointer text-[11px] text-ink-muted">
                Excluded evidence ({preview.excluded_evidence.length})
              </summary>
              <ul className="mt-2 space-y-1.5">
                {excluded.map((item) => (
                  <li key={item.id} className="text-[10px] leading-4">
                    <span className="font-mono text-ink-muted">{item.path}</span>{" "}
                    <span className="text-ink-faint">— {item.exclusion_reason}</span>
                  </li>
                ))}
              </ul>
            </details>
          ) : null}

          {preview.structural_facts.length > 0 ? (
            <details className="rounded-lg border border-line bg-canvas/40 p-2.5">
              <summary className="cursor-pointer text-[11px] text-ink-muted">
                Structural facts (not source citations)
              </summary>
              <ul className="mt-2 list-disc space-y-1 pl-4 text-[10px] leading-4 text-ink-faint">
                {preview.structural_facts.map((fact, index) => (
                  <li key={index}>{fact}</li>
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
                  <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap rounded border border-line bg-canvas p-2 font-mono text-[10px] leading-4 text-ink-muted">
                    {message.content}
                  </pre>
                </div>
              ))}
            </div>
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
                I understand that the selected source evidence above will be sent to the configured
                {preview.provider.local ? " local" : " remote"} provider.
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

          {status.consented && status.consent_current ? (
            <p className="font-mono text-[9px] text-ink-faint">
              consent fingerprint {status.config_fingerprint.slice(0, 20)}…
            </p>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line px-5 py-3">
          <Button variant="ghost" onClick={onCancel} disabled={asking}>
            Cancel
          </Button>
          <Button onClick={() => onConfirm(acknowledged)} disabled={!canSend || asking}>
            <Icon name="sparkles" className="size-3.5" />
            {asking ? "Asking provider…" : needsConsent ? "Consent and send" : "Send question"}
          </Button>
        </div>
      </div>
    </div>
  );
}
