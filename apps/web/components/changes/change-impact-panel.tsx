"use client";

import Link from "next/link";
import { useCallback, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/client";
import {
  fetchChangeImpact,
  type ChangedFile,
  type ChangedSymbol,
  type ChangeImpactNode,
  type ChangeImpactReport,
  type FreshnessState,
} from "@/lib/api/change-impact";
import { friendlyGitError, type GitStatus } from "@/lib/api/git";
import { startScan } from "@/lib/api/repos";
import { errorMessage, formatCount } from "@/lib/format";
import { cn } from "@/lib/utils/cn";

function sourceHref(repoId: number, path: string, line?: number | null): string {
  const params = new URLSearchParams({ repo: String(repoId), path });
  if (line) {
    params.set("line", String(line));
  }
  return `/explorer?${params.toString()}`;
}

function impactHref(repoId: number, path: string): string {
  return `/impact?${new URLSearchParams({ repo: String(repoId), path }).toString()}`;
}

function friendlyError(caught: unknown): string {
  return caught instanceof ApiError
    ? friendlyGitError(caught.code, caught.message)
    : errorMessage(caught);
}

function freshnessTone(state: FreshnessState): "ok" | "warn" | "danger" | "neutral" {
  if (state === "current") return "ok";
  if (state === "partially_current") return "warn";
  if (state === "stale") return "danger";
  return "neutral";
}

function freshnessLabel(state: FreshnessState): string {
  return state.replaceAll("_", " ");
}

function symbolTone(change: ChangedSymbol["change"]): "ok" | "warn" | "danger" | "accent" {
  if (change === "added") return "ok";
  if (change === "modified") return "warn";
  if (change === "deleted") return "danger";
  return "accent";
}

function SymbolRow({
  symbol,
  repoId,
  path,
}: {
  symbol: ChangedSymbol;
  repoId: number;
  path: string;
}) {
  return (
    <li className="flex flex-wrap items-center gap-1.5 rounded-md border border-line bg-canvas/40 px-2 py-1.5">
      <Badge tone={symbolTone(symbol.change)}>{symbol.change}</Badge>
      <span className="min-w-0 flex-1 break-all font-mono text-[10px] text-ink">
        {symbol.qualname}
      </span>
      <span className="text-[9px] text-ink-faint">{symbol.kind}</span>
      {symbol.ambiguous ? <Badge tone="warn">duplicate name</Badge> : null}
      {symbol.change === "renamed" && symbol.old_qualname ? (
        <span className="w-full break-all font-mono text-[9px] text-ink-faint">
          from {symbol.old_qualname}
        </span>
      ) : null}
      {symbol.start_line > 0 ? (
        <Link
          href={sourceHref(repoId, path, symbol.start_line)}
          className="text-[9px] text-accent hover:text-accent-strong"
        >
          lines {symbol.start_line}-{symbol.end_line}
        </Link>
      ) : null}
    </li>
  );
}

function ChangedFileCard({
  file,
  repoId,
}: {
  file: ChangedFile;
  repoId: number;
}) {
  const analysis = file.symbol_analysis;
  const groups: [string, ChangedSymbol[]][] = [
    ["added", analysis.added],
    ["modified", analysis.modified],
    ["deleted", analysis.deleted],
    ["renamed", analysis.renamed],
  ];
  return (
    <div className="rounded-lg border border-line bg-surface/40 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone="neutral">{file.change_type.replaceAll("_", " ")}</Badge>
        {file.staged ? <Badge tone="ok">staged</Badge> : null}
        {file.unstaged ? <Badge tone="warn">unstaged</Badge> : null}
        {file.untracked ? <Badge tone="neutral">untracked</Badge> : null}
        {file.binary ? <Badge tone="neutral">binary</Badge> : null}
        {!file.indexed ? <Badge tone="warn">not in index</Badge> : null}
        <span className="ml-auto text-[9px] text-ink-faint">
          {analysis.status} · {formatCount(analysis.counts.total)} symbol
          {analysis.counts.total === 1 ? "" : "s"}
        </span>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-2">
        <p className="min-w-0 flex-1 break-all font-mono text-[11px] text-ink">
          {file.path}
        </p>
        {file.old_path ? (
          <span className="break-all font-mono text-[9px] text-ink-faint">
            from {file.old_path}
          </span>
        ) : null}
        {file.change_type !== "deleted" && file.indexed ? (
          <Link
            href={sourceHref(repoId, file.path)}
            className="inline-flex items-center gap-1 text-[9px] text-accent hover:text-accent-strong"
          >
            <Icon name="code" className="size-3" />
            source
          </Link>
        ) : null}
        {file.indexed ? (
          <Link
            href={impactHref(repoId, file.path)}
            className="inline-flex items-center gap-1 text-[9px] text-ink-muted hover:text-ink"
          >
            <Icon name="branch" className="size-3" />
            impact
          </Link>
        ) : null}
      </div>
      {analysis.status !== "complete" ? (
        <p className="mt-1 text-[10px] leading-4 text-warn">
          {analysis.status === "unavailable"
            ? "Symbol comparison unavailable"
            : "Symbol comparison partial"}
          {analysis.reason ? `: ${analysis.reason}` : "."}
        </p>
      ) : null}
      {analysis.counts.total > 0 ? (
        <div className="mt-2 space-y-1.5">
          {groups.map(([label, symbols]) =>
            symbols.length > 0 ? (
              <div key={label}>
                <p className="mb-1 text-[9px] uppercase tracking-wide text-ink-faint">
                  {label} · {symbols.length}
                </p>
                <ul className="space-y-1">
                  {symbols.map((symbol) => (
                    <SymbolRow
                      key={`${label}:${symbol.qualname}:${symbol.start_line}`}
                      symbol={symbol}
                      repoId={repoId}
                      path={file.path}
                    />
                  ))}
                </ul>
              </div>
            ) : null,
          )}
        </div>
      ) : (
        <p className="mt-2 text-[10px] text-ink-faint">
          No added, modified, deleted or renamed symbols detected.
        </p>
      )}
      {file.warnings.length > 0 ? (
        <p className="mt-2 text-[9px] leading-4 text-ink-faint">
          {file.warnings.join(" ")}
        </p>
      ) : null}
    </div>
  );
}

function DependentRow({
  item,
  repoId,
}: {
  item: ChangeImpactNode;
  repoId: number;
}) {
  return (
    <li className="rounded-lg border border-line bg-canvas/40 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={item.direct ? "ok" : "neutral"}>
          {item.direct ? "direct" : `depth ${item.depth}`}
        </Badge>
        <Badge tone={item.confidence === "verified" ? "accent" : "warn"}>
          {item.confidence} import
        </Badge>
        {item.symbol_match ? <Badge tone="accent">changed symbol</Badge> : null}
        {item.symbol_match_ambiguous ? <Badge tone="warn">ambiguous symbol</Badge> : null}
        {item.is_test ? <Badge tone="warn">test</Badge> : null}
        {item.in_cycle ? <Badge tone="danger">cycle</Badge> : null}
        {item.changed_file ? <Badge tone="neutral">also changed</Badge> : null}
      </div>
      <p className="mt-2 break-all font-mono text-[11px] text-ink">{item.path}</p>
      {item.dependency_chain.length > 1 ? (
        <p className="mt-1 break-all font-mono text-[9px] leading-4 text-ink-faint">
          {item.dependency_chain.join(" → ")}
        </p>
      ) : null}
      {item.imported_names.length > 0 ? (
        <p className="mt-1 text-[10px] text-ink-muted">
          Imports:{" "}
          <span className="font-mono text-ink-faint">{item.imported_names.join(", ")}</span>
        </p>
      ) : null}
      {item.symbol_match_reason ? (
        <p className="mt-1 text-[10px] text-accent-strong">{item.symbol_match_reason}</p>
      ) : null}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Link
          href={sourceHref(repoId, item.path)}
          className="inline-flex h-7 items-center gap-1 rounded-md border border-line px-2 text-[10px] text-ink-muted transition-colors hover:border-accent/40 hover:text-ink"
        >
          <Icon name="code" className="size-3" />
          source
        </Link>
        <Link
          href={impactHref(repoId, item.path)}
          className="inline-flex h-7 items-center gap-1 rounded-md border border-line px-2 text-[10px] text-ink-muted transition-colors hover:border-accent/40 hover:text-ink"
        >
          <Icon name="branch" className="size-3" />
          open impact
        </Link>
      </div>
    </li>
  );
}

export function ChangeImpactPanel({
  repoId,
  status,
  dataVersion = 0,
}: {
  repoId: number | null;
  status: GitStatus | null;
  dataVersion?: number;
}) {
  const [report, setReport] = useState<ChangeImpactReport | null>(null);
  const [reportVersion, setReportVersion] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reindexing, setReindexing] = useState(false);
  const [reindexMessage, setReindexMessage] = useState<string | null>(null);
  const request = useRef(0);

  const analyze = useCallback(async () => {
    if (repoId === null) {
      return;
    }
    const current = request.current + 1;
    request.current = current;
    setLoading(true);
    setError(null);
    try {
      const data = await fetchChangeImpact(repoId, {
        depth: 5,
        maxNodes: 300,
        maxEdges: 800,
        maxChangedFiles: 200,
      });
      if (request.current === current) {
        setReport(data);
        setReportVersion(dataVersion);
      }
    } catch (caught) {
      if (request.current === current) {
        setReport(null);
        setError(friendlyError(caught));
      }
    } finally {
      if (request.current === current) {
        setLoading(false);
      }
    }
  }, [dataVersion, repoId]);

  const reindex = useCallback(async () => {
    if (repoId === null) {
      return;
    }
    setReindexing(true);
    setReindexMessage(null);
    try {
      const run = await startScan(repoId);
      setReindexMessage(
        `Re-index started (run ${run.run_id}). Refresh the analysis after indexing completes.`,
      );
    } catch (caught) {
      setReindexMessage(friendlyError(caught));
    } finally {
      setReindexing(false);
    }
  }, [repoId]);

  if (repoId === null) {
    return null;
  }

  const disabled = !status?.available;

  return (
    <Panel className="overflow-hidden">
      <div className="flex flex-wrap items-start gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-medium text-ink">Change impact</h2>
            {report ? (
              <Badge tone={report.summary.impact_verified ? "ok" : "warn"}>
                {report.summary.impact_verified ? "verified current" : "provisional"}
              </Badge>
            ) : null}
          </div>
          <p className="mt-0.5 text-[10px] text-ink-faint">
            Changed files and symbols, reverse dependency impact, dependency chains and
            test suggestions. Static imports only; no tests are executed.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {report?.freshness.reindex_recommended ? (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void reindex()}
              disabled={reindexing}
            >
              <Icon name="database" className="size-3.5" />
              {reindexing ? "Starting…" : "Re-index"}
            </Button>
          ) : null}
          <Button
            size="sm"
            onClick={() => void analyze()}
            disabled={disabled || loading}
          >
            <Icon name="branch" className="size-3.5" />
            {loading ? "Analyzing…" : report ? "Refresh analysis" : "Analyze changes"}
          </Button>
        </div>
      </div>

      {reindexMessage ? (
        <p className="border-b border-line bg-canvas/40 px-4 py-2 text-[11px] text-ink-muted">
          {reindexMessage}
        </p>
      ) : null}
      {error ? (
        <p
          role="alert"
          className="flex flex-wrap items-center gap-2 border-b border-danger/25 bg-danger/10 px-4 py-2.5 text-xs text-danger"
        >
          <span className="min-w-0 flex-1">{error}</span>
          <Button variant="secondary" size="sm" onClick={() => void analyze()} disabled={loading}>
            <Icon name="refresh" className="size-3.5" />
            Try again
          </Button>
        </p>
      ) : null}

      {disabled ? (
        <EmptyState
          icon={<Icon name="branch" className="size-5" />}
          title="Git changes are unavailable"
          description={
            status?.error_message ??
            "Change impact requires an exact-root Git repository with a usable worktree."
          }
        />
      ) : loading ? (
        <div className="space-y-3 p-4">
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-52 w-full" />
        </div>
      ) : !report ? (
        <EmptyState
          icon={<Icon name="branch" className="size-5" />}
          title="Analyze the current change set"
          description="Build a bounded report of changed symbols, direct and transitive dependents, dependency chains and potentially relevant tests."
          action={
            <Button onClick={() => void analyze()} disabled={loading}>
              <Icon name="branch" className="size-3.5" />
              Analyze changes
            </Button>
          }
        />
      ) : (
        <div className="space-y-4 p-4">
          {reportVersion !== dataVersion ? (
            <div
              role="status"
              className="flex flex-wrap items-center gap-2 rounded-panel border border-warn/30 bg-warn/10 px-3.5 py-2.5 text-[11px] text-warn"
            >
              <Icon name="alert" className="size-3.5 shrink-0" />
              <span className="min-w-0 flex-1">
                Git changes were refreshed after this impact analysis. The results below are historical
                and may not reflect the current working tree.
              </span>
              <Button variant="secondary" size="sm" onClick={() => void analyze()} disabled={loading}>
                <Icon name="refresh" className="size-3.5" />
                Re-run analysis
              </Button>
            </div>
          ) : null}
          <div
            role="status"
            className={cn(
              "flex flex-wrap items-center gap-2 rounded-panel border px-3.5 py-2.5 text-[11px]",
              report.freshness.state === "current"
                ? "border-ok/25 bg-ok/10 text-ok"
                : report.freshness.state === "partially_current"
                  ? "border-warn/25 bg-warn/10 text-warn"
                  : report.freshness.state === "stale"
                    ? "border-danger/25 bg-danger/10 text-danger"
                    : "border-line bg-surface text-ink-muted",
            )}
          >
            <Badge tone={freshnessTone(report.freshness.state)}>
              index {freshnessLabel(report.freshness.state)}
            </Badge>
            <span className="min-w-0 flex-1">{report.freshness.message}</span>
            <span className="text-[9px] opacity-80">
              generation {report.generation} · {formatCount(report.freshness.checked_files)} checked
              {" · "}
              {formatCount(report.freshness.verified_files)}/
              {formatCount(report.freshness.total_indexed_files)} content-verified
            </span>
          </div>

          {report.freshness.stale_files.length > 0 ? (
            <details className="rounded-lg border border-warn/25 bg-warn/5 px-3 py-2 text-[10px] text-warn">
              <summary className="cursor-pointer">
                {report.freshness.stale_count} stale file
                {report.freshness.stale_count === 1 ? "" : "s"} · show details
              </summary>
              <ul className="mt-2 space-y-1">
                {report.freshness.stale_files.slice(0, 12).map((item) => (
                  <li key={item.path} className="break-all">
                    <span className="font-mono">{item.path}</span> — {item.reason}
                    <span className="ml-1 text-[9px] opacity-70">
                      ({item.components.join(", ")})
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          ) : null}

          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
            {[
              ["Changed files", report.summary.changed_file_count],
              ["Changed symbols", report.summary.changed_symbol_count],
              ["Direct dependents", report.summary.direct_count],
              ["Transitive dependents", report.summary.indirect_count],
              ["Suggested tests", report.summary.test_count],
            ].map(([label, value]) => (
              <div
                key={String(label)}
                className="rounded-lg border border-line bg-canvas/40 p-3"
              >
                <p className="text-[9px] uppercase tracking-[0.12em] text-ink-faint">
                  {label}
                </p>
                <p className="mt-1 text-xl font-semibold tabular-nums text-ink">
                  {formatCount(Number(value))}
                </p>
              </div>
            ))}
          </div>

          <div>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-medium text-ink">Changed files and symbols</h3>
              <Badge tone="neutral">{report.changed_files.length} returned</Badge>
              {report.meta.changed_truncated ? (
                <Badge tone="warn">change set truncated</Badge>
              ) : null}
            </div>
            {report.changed_files.length === 0 ? (
              <p className="rounded-lg border border-line px-3 py-4 text-[11px] text-ink-faint">
                No staged, unstaged or untracked changes were found.
              </p>
            ) : (
              <div className="space-y-2">
                {report.changed_files.map((file) => (
                  <ChangedFileCard key={file.path} file={file} repoId={repoId} />
                ))}
              </div>
            )}
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <section>
              <div className="mb-2 flex items-center gap-2">
                <h3 className="text-sm font-medium text-ink">Direct dependents</h3>
                <Badge tone="ok">{report.summary.direct_count}</Badge>
              </div>
              {report.direct_dependents.length === 0 ? (
                <p className="rounded-lg border border-line px-3 py-4 text-[11px] text-ink-faint">
                  No indexed file directly imports a changed file.
                </p>
              ) : (
                <ul className="space-y-2">
                  {report.direct_dependents.map((item) => (
                    <DependentRow key={item.id} item={item} repoId={repoId} />
                  ))}
                </ul>
              )}
            </section>
            <section>
              <div className="mb-2 flex items-center gap-2">
                <h3 className="text-sm font-medium text-ink">Transitive dependents</h3>
                <Badge tone="neutral">{report.summary.indirect_count}</Badge>
              </div>
              {report.indirect_dependents.length === 0 ? (
                <p className="rounded-lg border border-line px-3 py-4 text-[11px] text-ink-faint">
                  No indirect dependents were found within the selected depth.
                </p>
              ) : (
                <ul className="space-y-2">
                  {report.indirect_dependents.map((item) => (
                    <DependentRow key={item.id} item={item} repoId={repoId} />
                  ))}
                </ul>
              )}
            </section>
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <section>
              <div className="mb-2 flex items-center gap-2">
                <h3 className="text-sm font-medium text-ink">Dependency chains</h3>
                <Badge tone="neutral">{report.dependency_chains.length}</Badge>
              </div>
              {report.dependency_chains.length === 0 ? (
                <p className="rounded-lg border border-line px-3 py-4 text-[11px] text-ink-faint">
                  No dependency chains were found.
                </p>
              ) : (
                <ul className="space-y-1.5">
                  {report.dependency_chains.slice(0, 12).map((chain) => (
                    <li
                      key={`${chain.seed_path}:${chain.dependent_path}:${chain.chain.join(">")}`}
                      className="rounded-md border border-line bg-canvas/40 px-2.5 py-2"
                    >
                      <div className="flex items-center gap-1.5">
                        <Badge tone={chain.confidence === "verified" ? "accent" : "warn"}>
                          {chain.confidence}
                        </Badge>
                        <span className="text-[9px] text-ink-faint">
                          {chain.depth} step{chain.depth === 1 ? "" : "s"}
                        </span>
                      </div>
                      <p className="mt-1 break-all font-mono text-[9px] leading-4 text-ink-muted">
                        {chain.chain.join(" → ")}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section>
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-medium text-ink">Suggested tests</h3>
                <Badge tone="ok">{report.summary.discovered_test_count} discovered</Badge>
                <Badge tone="warn">{report.summary.heuristic_test_count} heuristic</Badge>
              </div>
              {report.suggested_tests.length === 0 ? (
                <p className="rounded-lg border border-line px-3 py-4 text-[11px] text-ink-faint">
                  No test files were suggested by path or reverse-import heuristics.
                </p>
              ) : (
                <ul className="space-y-2">
                  {report.suggested_tests.map((test) => (
                    <li
                      key={test.path}
                      className="rounded-lg border border-line bg-canvas/40 p-2.5"
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone={test.evidence === "discovered" ? "ok" : "warn"}>
                          {test.evidence}
                        </Badge>
                        <Badge tone="neutral">{test.confidence}</Badge>
                        {test.direct ? <Badge tone="accent">direct</Badge> : null}
                      </div>
                      <Link
                        href={sourceHref(repoId, test.path)}
                        className="mt-1 block break-all font-mono text-[10px] text-ink hover:text-accent-strong"
                      >
                        {test.path}
                      </Link>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[9px] leading-4 text-ink-faint">
                        {test.reasons.map((reason, index) => (
                          <li key={`${index}:${reason}`}>{reason}</li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              )}
              <p className="mt-2 text-[9px] leading-4 text-ink-faint">
                Suggestions are not test results. RepoAtlas does not execute tests in this
                phase and never claims a test passed.
              </p>
            </section>
          </div>

          {report.cycle_groups.length > 0 ? (
            <section>
              <div className="mb-2 flex items-center gap-2">
                <h3 className="text-sm font-medium text-ink">Dependency cycles</h3>
                <Badge tone="danger">{report.cycle_groups.length}</Badge>
              </div>
              <ul className="space-y-1.5">
                {report.cycle_groups.map((group) => (
                  <li
                    key={group.join(">")}
                    className="break-all rounded-md border border-danger/25 bg-danger/5 px-2.5 py-2 font-mono text-[9px] text-danger"
                  >
                    {group.join(" ↔ ")}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {report.meta.warnings.length > 0 || report.meta.suggestion ? (
            <details className="rounded-lg border border-line bg-canvas/40 px-3 py-2 text-[10px] text-ink-muted">
              <summary className="cursor-pointer text-ink-faint">
                Partial-result details
              </summary>
              {report.meta.suggestion ? (
                <p className="mt-2">{report.meta.suggestion}</p>
              ) : null}
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {report.meta.warnings.map((warning, index) => (
                  <li key={`${index}:${warning}`}>{warning}</li>
                ))}
              </ul>
            </details>
          ) : null}

          <details className="rounded-lg border border-line bg-canvas/40 px-3 py-2 text-[10px] text-ink-muted">
            <summary className="cursor-pointer text-ink-faint">Limitations</summary>
            <ul className="mt-2 list-disc space-y-1 pl-4 leading-4">
              {report.limitations.map((limitation, index) => (
                <li key={`${index}:${limitation}`}>{limitation}</li>
              ))}
            </ul>
          </details>

          <div className="flex flex-wrap items-center gap-3 text-[10px]">
            <Link
              href={`/architecture?repo=${repoId}`}
              className="inline-flex items-center gap-1 text-accent hover:text-accent-strong"
            >
              <Icon name="graph" className="size-3" />
              Open Architecture map
            </Link>
            <Link
              href={`/impact?repo=${repoId}`}
              className="inline-flex items-center gap-1 text-ink-muted hover:text-ink"
            >
              <Icon name="branch" className="size-3" />
              Open Impact workspace
            </Link>
          </div>
        </div>
      )}
    </Panel>
  );
}
