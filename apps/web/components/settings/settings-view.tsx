"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { RepositorySelector } from "@/components/repositories/repository-selector";
import { RepositoryStatusBadge } from "@/components/repositories/repository-status";
import { useApiHealth } from "@/components/system/api-status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { getAIStatus, type AIStatus } from "@/lib/api/ai";
import { errorMessage, formatCount, formatRelativeTime } from "@/lib/format";
import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 py-1.5">
      <dt className="text-ink-faint">{label}</dt>
      <dd className="min-w-0 break-words text-right text-ink-muted">{children}</dd>
    </div>
  );
}

export function SettingsView() {
  const health = useApiHealth();
  const { repositories, repository, selectRepository, loading: reposLoading } =
    useRepositorySelection();
  const repoId = repository?.id ?? null;
  const aiKey = repoId === null ? null : String(repoId);
  const [aiState, setAiState] = useState<{
    key: string;
    status?: AIStatus;
    error?: string;
  } | null>(null);
  const aiStatus = aiState?.key === aiKey ? aiState.status ?? null : null;
  const aiError = aiState?.key === aiKey ? aiState.error ?? null : null;
  const aiLoading = repoId !== null && aiState?.key !== aiKey;

  useEffect(() => {
    if (repoId === null || aiKey === null) {
      return;
    }
    let cancelled = false;
    getAIStatus(repoId).then(
      (value) => {
        if (!cancelled) {
          setAiState({ key: aiKey, status: value });
        }
      },
      (caught: unknown) => {
        if (!cancelled) {
          setAiState({ key: aiKey, error: errorMessage(caught) });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [repoId, aiKey]);

  const healthOnline = health.state.status === "online";

  return (
    <div className="space-y-4">
      <Panel className="p-5">
        <div className="flex flex-wrap items-start gap-3">
          <span className="flex size-10 items-center justify-center rounded-xl border border-line bg-surface-raised text-accent">
            <Icon name="settings" className="size-5" />
          </span>
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-medium text-ink">Settings & about</h2>
            <p className="mt-0.5 text-[11px] leading-5 text-ink-faint">
              Read-only status for the local installation. Provider credentials and indexing limits are
              configured in the backend environment; this page never displays secret values.
            </p>
          </div>
          <Badge tone="accent">v1.0</Badge>
        </div>

        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          <div className="rounded-lg border border-line bg-canvas/40 p-3">
            <p className="text-[9px] uppercase tracking-wide text-ink-faint">Application</p>
            <p className="mt-1 font-mono text-xs text-ink">
              {health.state.status === "online"
                ? `RepoAtlas API v${health.state.data.version}`
                : "Version unavailable"}
            </p>
          </div>
          <div className="rounded-lg border border-line bg-canvas/40 p-3">
            <p className="text-[9px] uppercase tracking-wide text-ink-faint">Backend</p>
            <p className="mt-1 text-xs text-ink">
              {health.state.status === "online"
                ? "Connected"
                : health.state.status === "loading"
                  ? "Checking…"
                  : "Unavailable"}
            </p>
          </div>
          <div className="rounded-lg border border-line bg-canvas/40 p-3">
            <p className="text-[9px] uppercase tracking-wide text-ink-faint">Repositories</p>
            <p className="mt-1 font-mono text-xs text-ink">
              {reposLoading ? "Loading…" : formatCount(repositories.length)}
            </p>
          </div>
        </div>
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel className="p-4">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-medium text-ink">Backend connection</h2>
            <Badge tone={healthOnline ? "ok" : health.state.status === "loading" ? "neutral" : "danger"}>
              {healthOnline ? "online" : health.state.status === "loading" ? "checking" : "offline"}
            </Badge>
          </div>
          {health.state.status === "loading" ? (
            <div className="mt-3 space-y-2">
              <Skeleton className="h-3.5 w-2/3" />
              <Skeleton className="h-3.5 w-1/2" />
            </div>
          ) : health.state.status === "online" ? (
            <dl className="mt-3 divide-y divide-line text-[11px]">
              <Detail label="Service">
                <span className="font-mono">{health.state.data.service}</span>
              </Detail>
              <Detail label="Version">
                <span className="font-mono">{health.state.data.version}</span>
              </Detail>
              <Detail label="Endpoint">
                <span className="font-mono">/api/v1/health</span>
              </Detail>
              <Detail label="Latency">
                <span className="font-mono">{health.state.latencyMs} ms</span>
              </Detail>
            </dl>
          ) : (
            <div className="mt-3 space-y-3">
              <p className="text-[11px] leading-5 text-danger">{health.state.message}</p>
              <p className="text-[10px] leading-4 text-ink-faint">
                Start the API from the repository root with{" "}
                <code className="font-mono">uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir apps/api</code>.
              </p>
              <Button variant="secondary" size="sm" onClick={() => void health.refresh()}>
                <Icon name="refresh" className="size-3.5" />
                Retry connection
              </Button>
            </div>
          )}
          <p className="mt-3 text-[10px] leading-4 text-ink-faint">
            Indexing and analysis are local. The backend binds to loopback in the documented setup.
          </p>
        </Panel>

        <Panel className="p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-medium text-ink">AI provider</h2>
            {repository ? (
              <RepositorySelector
                repositories={repositories}
                value={repository.id}
                onChange={selectRepository}
                ariaLabel="AI repository"
              />
            ) : null}
          </div>
          {!repository ? (
            <p className="mt-3 text-[11px] text-ink-faint">
              Import and select a repository to inspect its AI configuration and consent state.
            </p>
          ) : aiLoading ? (
            <div className="mt-3 space-y-2">
              <Skeleton className="h-3.5 w-2/3" />
              <Skeleton className="h-3.5 w-1/2" />
            </div>
          ) : aiError ? (
            <p role="alert" className="mt-3 text-[11px] text-danger">
              {aiError}
            </p>
          ) : aiStatus ? (
            <dl className="mt-3 divide-y divide-line text-[11px]">
              <Detail label="AI">
                <span>{aiStatus.enabled ? "enabled" : "disabled"}</span>
              </Detail>
              <Detail label="Configured">
                <span>{aiStatus.configured ? "yes" : "no"}</span>
              </Detail>
              <Detail label="Provider">
                <span className="font-mono">
                  {aiStatus.provider}
                  {aiStatus.model ? ` / ${aiStatus.model}` : ""}
                </span>
              </Detail>
              <Detail label="Consent">
                <span>{aiStatus.consent_current ? "current" : "not granted"}</span>
              </Detail>
              <Detail label="Configuration fingerprint">
                <span className="font-mono text-[10px]">
                  {aiStatus.config_fingerprint.slice(0, 24)}…
                </span>
              </Detail>
            </dl>
          ) : null}
          <div className="mt-3 border-t border-line pt-3 text-[10px] leading-4 text-ink-faint">
            Provider settings and API keys live only in the backend environment. Source evidence is sent
            to an external provider only after explicit per-repository consent.
            {repository ? (
              <Link
                href="/assistant"
                className="ml-1 inline-flex items-center gap-0.5 text-accent hover:text-accent-strong"
              >
                Open AI Assistant <Icon name="arrow-right" className="size-2.5" />
              </Link>
            ) : null}
          </div>
        </Panel>
      </div>

      <Panel className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-medium text-ink">Repository indexing</h2>
          {repository ? <RepositoryStatusBadge status={repository.status} /> : null}
        </div>
        {!repository ? (
          <EmptyState
            icon={<Icon name="repositories" className="size-5" />}
            title="No repository selected"
            description="Import and index a repository to see its generation and indexing details."
            action={
              <Link
                href="/repositories"
                className="inline-flex h-9 items-center gap-2 rounded-lg bg-accent px-3.5 text-[13px] font-medium text-canvas transition-colors hover:bg-accent-strong"
              >
                Open Repositories
                <Icon name="arrow-right" className="size-3.5" />
              </Link>
            }
          />
        ) : (
          <>
            <dl className="mt-3 grid gap-x-6 gap-y-1 text-[11px] sm:grid-cols-2">
              <Detail label="Repository">
                <span data-testid="settings-repository-name" className="font-mono">
                  {repository.name}
                </span>
              </Detail>
              <Detail label="Generation">
                <span className="font-mono">{repository.index_generation}</span>
              </Detail>
              <Detail label="Files">
                <span className="font-mono">{formatCount(repository.file_count)}</span>
              </Detail>
              <Detail label="Folders">
                <span className="font-mono">{formatCount(repository.directory_count)}</span>
              </Detail>
              <Detail label="Symbols">
                <span className="font-mono">{formatCount(repository.symbol_count)}</span>
              </Detail>
              <Detail label="Resolved imports">
                <span className="font-mono">{formatCount(repository.import_count)}</span>
              </Detail>
              <Detail label="Dependencies">
                <span className="font-mono">{formatCount(repository.dependency_count)}</span>
              </Detail>
              <Detail label="Last indexed">
                <span>{formatRelativeTime(repository.last_indexed_at)}</span>
              </Detail>
            </dl>
            <p className="mt-3 text-[10px] leading-4 text-ink-faint">
              {repository.status === "new"
                ? "This repository has not been scanned yet. Open Repositories and run Scan."
                : repository.status === "indexing"
                  ? "Indexing is running. Some analysis may be incomplete until it finishes."
                  : repository.status === "error"
                    ? "The last indexing run failed. Open Repositories to retry."
                    : "The index reflects the last successful scan. Re-index after major changes for current dependency analysis."}
            </p>
          </>
        )}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel className="p-4">
          <h2 className="text-sm font-medium text-ink">Privacy & security</h2>
          <ul className="mt-3 list-disc space-y-1.5 pl-4 text-[11px] leading-5 text-ink-muted">
            <li>Repository indexing, parsing and dependency analysis run locally.</li>
            <li>
              Source evidence is sent to an external AI provider only when AI is enabled and
              per-repository consent is current.
            </li>
            <li>
              AI previews show the exact evidence before transmission; no source is sent during preview.
            </li>
            <li>API keys stay in the backend environment and are never returned to the browser.</li>
            <li>Report exports contain validated citations, not source snippets or absolute paths.</li>
            <li>Git inspection is read-only and limited to exact-root worktrees.</li>
          </ul>
          <p className="mt-3 text-[10px] leading-4 text-ink-faint">
            See <span className="font-mono">docs/SECURITY.md</span> for the threat model and controls.
          </p>
        </Panel>

        <Panel className="p-4">
          <h2 className="text-sm font-medium text-ink">Current limitations</h2>
          <ul className="mt-3 list-disc space-y-1.5 pl-4 text-[11px] leading-5 text-ink-muted">
            <li>AST-backed intelligence supports Python, JavaScript, TypeScript and TSX.</li>
            <li>Git intelligence supports exact-root worktrees; nested and linked worktrees are rejected.</li>
            <li>
              Function call graphs and test impact are static evidence. Dynamic dispatch, reflection,
              callbacks and unresolved imports may be missing.
            </li>
            <li>
              Tests are never executed. Static test impact is potential coverage; imported aggregate
              coverage does not identify which individual test executed a function.
            </li>
            <li>AI is disabled by default and requires backend configuration plus per-repository consent.</li>
            <li>
              Review reports are short-lived in-memory exports. A completed review is restored in the
              current browser tab, but server-side export expires after one hour or an API restart.
            </li>
          </ul>
        </Panel>
      </div>
    </div>
  );
}
