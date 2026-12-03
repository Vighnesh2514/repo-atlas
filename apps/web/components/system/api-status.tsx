"use client";

import { createContext, useContext, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { useApiHealthSource, type ApiHealthResult, type ApiHealthState } from "@/lib/hooks/use-api-health";
import { cn } from "@/lib/utils/cn";

const ApiHealthContext = createContext<ApiHealthResult | null>(null);

/**
 * One health request per page, shared by the header pill and the dashboard
 * card. Mounting two independent pollers would double the traffic for no gain.
 */
export function ApiHealthProvider({ children }: { children: ReactNode }) {
  const value = useApiHealthSource();
  return <ApiHealthContext.Provider value={value}>{children}</ApiHealthContext.Provider>;
}

export function useApiHealth(): ApiHealthResult {
  const context = useContext(ApiHealthContext);
  if (context === null) {
    throw new Error("useApiHealth must be used within ApiHealthProvider");
  }
  return context;
}

type Tone = "loading" | "online" | "offline";

const dotClasses: Record<Tone, string> = {
  loading: "bg-warn animate-pulse",
  online: "bg-ok shadow-[0_0_0_3px_rgba(70,217,139,0.12)]",
  offline: "bg-danger shadow-[0_0_0_3px_rgba(242,125,125,0.12)]",
};

function StatusDot({ tone }: { tone: Tone }) {
  return <span aria-hidden="true" className={cn("size-1.5 rounded-full", dotClasses[tone])} />;
}

function toneFor(state: ApiHealthState): Tone {
  if (state.status === "online") return "online";
  if (state.status === "offline") return "offline";
  return "loading";
}

/** Compact connection indicator for the top bar. */
export function ApiStatusPill() {
  const health = useApiHealth();
  const tone = toneFor(health.state);

  const label =
    tone === "online"
      ? "API online"
      : tone === "offline"
        ? "API offline"
        : "Checking API";

  return (
    <button
      type="button"
      onClick={() => void health.refresh()}
      aria-label={`${label}. Re-check connection.`}
      title="Re-check backend connection"
      className={cn(
        "inline-flex h-8 items-center gap-2 rounded-full border px-2.5 text-[11px] font-medium transition-colors",
        tone === "online" && "border-ok/25 bg-ok/10 text-ok",
        tone === "offline" && "border-danger/25 bg-danger/10 text-danger",
        tone === "loading" && "border-line bg-surface-raised text-ink-muted",
      )}
    >
      <StatusDot tone={tone} />
      <span aria-hidden="true" className="hidden sm:inline">
        {label}
      </span>
    </button>
  );
}

function DetailRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-4">
      <dt className="text-ink-faint">{label}</dt>
      <dd className="text-right">{children}</dd>
    </div>
  );
}

/** Full connection card used on the dashboard. */
export function ApiStatusCard() {
  const { state, refresh, lastChecked } = useApiHealth();
  const tone = toneFor(state);

  return (
    <Panel className="overflow-hidden">
      <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
        <div className="flex items-center gap-2.5">
          <span className="flex size-8 items-center justify-center rounded-lg border border-line bg-surface-raised text-ink-muted">
            <Icon name="database" className="size-4" />
          </span>
          <div>
            <h2 className="text-sm font-medium text-ink">System status</h2>
            <p className="text-[11px] text-ink-faint">Local API connection</p>
          </div>
        </div>
        <Badge tone={tone === "online" ? "ok" : tone === "offline" ? "danger" : "neutral"}>
          {tone === "online" ? "Connected" : tone === "offline" ? "Unreachable" : "Checking"}
        </Badge>
      </div>

      <div className="px-5 py-4" role="status" aria-live="polite">
        {state.status === "loading" ? (
          <div className="space-y-3">
            <Skeleton className="h-3.5 w-2/3" />
            <Skeleton className="h-3.5 w-1/2" />
            <Skeleton className="h-3.5 w-3/5" />
            <p className="pt-1 text-[11px] text-ink-faint">Contacting the local API…</p>
          </div>
        ) : null}

        {state.status === "online" ? (
          <div className="space-y-4">
            <dl className="space-y-3 text-xs">
              <DetailRow label="Service">
                <span className="font-mono text-ink">{state.data.service}</span>
              </DetailRow>
              <DetailRow label="Version">
                <span className="font-mono text-ink">{`v${state.data.version}`}</span>
              </DetailRow>
              <DetailRow label="Endpoint">
                <span className="font-mono text-ink-muted">/api/v1/health</span>
              </DetailRow>
              <DetailRow label="Latency">
                <span className="font-mono text-ink-muted">{state.latencyMs} ms</span>
              </DetailRow>
            </dl>
            <p className="border-t border-line pt-3 text-[11px] leading-relaxed text-ink-faint">
              Repository indexing and static analysis stay local. AI source evidence leaves this
              machine only when a provider is enabled and you explicitly grant consent.
            </p>
          </div>
        ) : null}

        {state.status === "offline" ? (
          <div className="space-y-3">
            <p className="text-xs leading-relaxed text-ink-muted">{state.message}</p>
            <div>
              <p className="text-[11px] text-ink-faint">Start the API from the repository root:</p>
              <code className="mt-1.5 block overflow-x-auto rounded-md border border-line bg-canvas px-2.5 py-2 font-mono text-[11px] text-ink-muted">
                uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir apps/api
              </code>
            </div>
            <Button variant="secondary" size="sm" onClick={() => void refresh()}>
              <Icon name="refresh" className="size-3.5" />
              Retry connection
            </Button>
          </div>
        ) : null}
      </div>

      <div className="flex items-center justify-between border-t border-line px-5 py-3">
        <span className="text-[11px] text-ink-faint">
          {lastChecked
            ? `Checked at ${lastChecked.toLocaleTimeString(undefined, {
                hour: "2-digit",
                minute: "2-digit",
                second: "2-digit",
              })}`
            : "Awaiting first check"}
        </span>
        <Button variant="ghost" size="sm" onClick={() => void refresh()} aria-label="Refresh status">
          <Icon name="refresh" className="size-3.5" />
          Refresh
        </Button>
      </div>
    </Panel>
  );
}
