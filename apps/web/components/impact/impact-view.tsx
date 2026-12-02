"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { ImpactGraph } from "@/components/impact/impact-graph";
import {
  ImpactDependentList,
  ImpactLimitations,
  ImpactNodeDetails,
  ImpactSummaryCards,
  ImpactTestCandidates,
} from "@/components/impact/impact-report";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { RepositoryReadinessNotice } from "@/components/repositories/repository-readiness-notice";
import { RepositorySelector } from "@/components/repositories/repository-selector";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchImpact, type ImpactNode, type ImpactReport } from "@/lib/api/impact";
import { listSymbols, type SymbolItem } from "@/lib/api/intelligence";
import { getRepository, searchFiles, type SearchResult } from "@/lib/api/repos";
import { isStaleGeneration } from "@/lib/api/client";
import { errorMessage, formatCount } from "@/lib/format";
import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";
import { cn } from "@/lib/utils/cn";

const DEPTH_OPTIONS = [1, 2, 3, 4, 5];

function SymbolSelect({
  value,
  symbols,
  total,
  loading,
  error,
  disabled,
  onChange,
}: {
  value: number | null;
  symbols: SymbolItem[];
  total: number;
  loading: boolean;
  error: string | null;
  disabled: boolean;
  onChange: (value: number | null) => void;
}) {
  return (
    <label className="flex min-w-[220px] flex-1 items-center gap-1.5 text-[11px] text-ink-faint">
      <span className="shrink-0">Symbol</span>
      <select
        value={value ?? ""}
        onChange={(event) =>
          onChange(event.target.value ? Number(event.target.value) : null)
        }
        aria-label="Impact symbol"
        disabled={disabled || loading || symbols.length === 0}
        className="h-8 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 text-[11px] text-ink focus:border-accent/60 focus:outline-none disabled:opacity-50"
      >
        <option value="">
          {loading
            ? "Loading symbols…"
            : symbols.length === 0
              ? "File-level impact (no symbols)"
              : `File-level impact (${formatCount(total)} symbols)`}
        </option>
        {symbols.map((symbol) => (
          <option key={symbol.id} value={symbol.id}>
            {symbol.kind} {symbol.qualname} · lines {symbol.start_line}-{symbol.end_line}
          </option>
        ))}
      </select>
      {error ? <span className="text-danger">{error}</span> : null}
    </label>
  );
}

export function ImpactView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const paramRepo = Number(searchParams.get("repo") ?? "");
  const initialRepo = Number.isInteger(paramRepo) && paramRepo > 0 ? paramRepo : null;
  const initialPath = searchParams.get("path") ?? "";

  const {
    repositories,
    repository,
    selectRepository: selectRepositoryId,
    loading: reposLoading,
    error: reposError,
    refresh,
  } = useRepositorySelection(initialRepo);
  const repoId = repository?.id ?? null;

  const [path, setPath] = useState(initialPath);
  const [symbolId, setSymbolId] = useState<number | null>(null);
  const [depth, setDepth] = useState(5);
  const [report, setReport] = useState<ImpactReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<number | null>(null);
  const [currentGeneration, setCurrentGeneration] = useState<number | null>(
    repository?.index_generation ?? null,
  );
  const [checkingGeneration, setCheckingGeneration] = useState(false);
  const [generationError, setGenerationError] = useState<string | null>(null);
  const autoStarted = useRef(false);
  const impactRequest = useRef(0);
  const generationRequest = useRef(0);

  const [fileQuery, setFileQuery] = useState("");
  const [fileResults, setFileResults] = useState<SearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);

  const symbolsKey = repoId !== null && path ? `${repoId}:${path}` : null;
  const [symbolsState, setSymbolsState] = useState<{
    key: string;
    items: SymbolItem[];
    total: number;
    // Generation the symbol ids were produced from. Passed with symbol impact
    // requests so a stale id is rejected instead of resolving to another symbol.
    generation: number | null;
    error?: string;
  } | null>(null);
  const symbols = symbolsState?.key === symbolsKey ? symbolsState.items : [];
  const symbolsTotal = symbolsState?.key === symbolsKey ? symbolsState.total : 0;
  const symbolsError = symbolsState?.key === symbolsKey ? symbolsState.error : undefined;
  const symbolsLoading = Boolean(symbolsKey) && symbolsState?.key !== symbolsKey;

  const onFileQueryChange = (value: string) => {
    setFileQuery(value);
    if (value.trim().length < 2) {
      setFileResults([]);
      setSearchError(null);
      setSearching(false);
      return;
    }
    setSearching(true);
  };

  useEffect(() => {
    const query = fileQuery.trim();
    if (repoId === null || query.length < 2) {
      return;
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      void (async () => {
        try {
          const results = await searchFiles(repoId, query);
          if (!cancelled) {
            setFileResults(results);
            setSearchError(null);
            setSearching(false);
          }
        } catch (caught) {
          if (!cancelled) {
            setSearchError(errorMessage(caught));
            setSearching(false);
          }
        }
      })();
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [fileQuery, repoId]);

  useEffect(() => {
    if (repoId === null || !path || !symbolsKey) {
      return;
    }
    let cancelled = false;
    // Capture the generation before the request: a generation read afterwards
    // could be newer than the symbols actually returned.
    const generationAtLoad = repository?.index_generation ?? null;
    void (async () => {
      try {
        const data = await listSymbols(repoId, { path, limit: 200 });
        if (!cancelled) {
          setSymbolsState({
            key: symbolsKey,
            items: data.symbols,
            total: data.total,
            generation: generationAtLoad,
          });
        }
      } catch (caught) {
        if (!cancelled) {
          setSymbolsState({
            key: symbolsKey,
            items: [],
            total: 0,
            generation: generationAtLoad,
            error: errorMessage(caught),
          });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [repoId, path, symbolsKey, repository?.index_generation]);

  const analyze = useCallback(
    async (targetPath: string, targetSymbolId: number | null) => {
      if (repoId === null) {
        return;
      }
      const trimmed = targetPath.trim();
      if (!trimmed) {
        setError("Choose a file to analyze.");
        return;
      }
      const request = impactRequest.current + 1;
      impactRequest.current = request;
      generationRequest.current += 1;
      setCheckingGeneration(false);
      setLoading(true);
      setError(null);
      setGenerationError(null);
      const symbolGeneration =
        targetSymbolId !== null && symbolsState?.key === symbolsKey
          ? symbolsState.generation
          : null;
      try {
        const data = await fetchImpact(repoId, trimmed, {
          symbolId: targetSymbolId,
          generation: targetSymbolId !== null ? symbolGeneration : null,
          depth,
          maxNodes: 200,
        });
        if (impactRequest.current !== request) {
          return;
        }
        setReport(data);
        setSelectedNodeId(data.seed.id);
        setCurrentGeneration(data.generation);
        setGenerationError(null);
      } catch (caught) {
        if (impactRequest.current !== request) {
          return;
        }
        if (isStaleGeneration(caught)) {
          // The symbol id belongs to an older generation. Drop it, refresh the
          // repository, and never retry the stale id.
          setReport(null);
          setSymbolId(null);
          setError(null);
          setGenerationError(
            "The repository index changed. Choose the symbol again after the refresh.",
          );
          // refresh() reports its own failures through the repository error
          // banner; the stale notice stays visible above it.
          await refresh();
          return;
        }
        setReport(null);
        setError(errorMessage(caught));
      } finally {
        if (impactRequest.current === request) {
          setLoading(false);
        }
      }
    },
    [repoId, depth, symbolsKey, symbolsState, refresh],
  );

  useEffect(() => {
    if (autoStarted.current || repoId === null || !initialPath) {
      return;
    }
    autoStarted.current = true;
    void analyze(initialPath, null);
  }, [repoId, initialPath, analyze]);

  const checkGeneration = useCallback(async () => {
    if (repoId === null || report === null) {
      return;
    }
    const request = generationRequest.current + 1;
    generationRequest.current = request;
    setCheckingGeneration(true);
    try {
      const current = await getRepository(repoId);
      if (generationRequest.current === request) {
        setCurrentGeneration(current.index_generation);
        setGenerationError(null);
      }
    } catch (caught) {
      if (generationRequest.current === request) {
        setGenerationError(errorMessage(caught));
      }
    } finally {
      if (generationRequest.current === request) {
        setCheckingGeneration(false);
      }
    }
  }, [repoId, report]);

  useEffect(() => {
    if (repoId === null || report === null) {
      return;
    }
    const timer = setInterval(() => {
      void checkGeneration();
    }, 15_000);
    return () => clearInterval(timer);
  }, [repoId, report, checkGeneration]);

  const stale = report !== null && currentGeneration !== null && report.generation !== currentGeneration;
  const generationConfirmed =
    report !== null &&
    currentGeneration !== null &&
    report.generation === currentGeneration &&
    !generationError;

  const selectRepository = (value: string) => {
    impactRequest.current += 1;
    generationRequest.current += 1;
    const nextId = Number(value);
    const nextRepository = repositories.find((item) => item.id === nextId);
    selectRepositoryId(nextId);
    router.replace(`/impact?repo=${nextId}`, { scroll: false });
    setPath("");
    setSymbolId(null);
    setReport(null);
    setSelectedNodeId(null);
    setError(null);
    setCurrentGeneration(nextRepository?.index_generation ?? null);
    setGenerationError(null);
    setCheckingGeneration(false);
    setFileQuery("");
    setFileResults([]);
    setSearchError(null);
  };

  const selectFile = (nextPath: string) => {
    impactRequest.current += 1;
    generationRequest.current += 1;
    setCheckingGeneration(false);
    setPath(nextPath);
    setSymbolId(null);
    setReport(null);
    setSelectedNodeId(null);
    setError(null);
    setGenerationError(null);
    setFileQuery("");
    setFileResults([]);
    setSearchError(null);
  };

  const analyzeAnother = (nextPath: string) => {
    selectFile(nextPath);
    void analyze(nextPath, null);
  };

  const selectedNode: ImpactNode | null =
    report?.nodes.find((node) => node.id === selectedNodeId) ?? null;

  if (reposLoading && repositories.length === 0) {
    return (
      <Panel className="p-6">
        <Skeleton className="h-9 w-56" />
        <Skeleton className="mt-4 h-[520px] w-full" />
      </Panel>
    );
  }

  if (reposError) {
    return (
      <Panel className="p-6">
        {generationError ? (
          <p role="status" className="mb-3 text-sm text-warn">
            {generationError}
          </p>
        ) : null}
        <p role="alert" className="text-sm text-danger">
          {reposError}
        </p>
        <Button variant="secondary" size="sm" className="mt-4" onClick={() => void refresh()}>
          <Icon name="refresh" className="size-3.5" />
          Try again
        </Button>
      </Panel>
    );
  }

  if (!repository) {
    return (
      <Panel>
        <EmptyState
          icon={<Icon name="branch" className="size-5" />}
          title="No repositories yet"
          description="Import and index a repository before analyzing dependency impact."
          action={
            <Link
              href="/repositories"
              className="inline-flex h-9 items-center gap-2 rounded-lg bg-accent px-3.5 text-[13px] font-medium text-canvas transition-colors hover:bg-accent-strong"
            >
              Go to Repositories
              <Icon name="arrow-right" className="size-3.5" />
            </Link>
          }
        />
      </Panel>
    );
  }

  return (
    <div className="space-y-4">
      {generationError && report === null ? (
        <p role="status" className="text-sm text-warn">
          {generationError}
        </p>
      ) : null}
      <RepositoryReadinessNotice repository={repository} compact />
      <Panel className="p-3">
        <div className="flex flex-wrap items-center gap-2">
          <RepositorySelector
            repositories={repositories}
            value={repository.id}
            onChange={(nextRepoId) => selectRepository(String(nextRepoId))}
            ariaLabel="Impact repository"
          />

          <label className="flex items-center gap-1.5 text-[11px] text-ink-faint">
            <span className="shrink-0">Depth</span>
            <select
              value={depth}
              onChange={(event) => setDepth(Number(event.target.value))}
              aria-label="Impact depth"
              className="h-8 rounded-lg border border-line bg-surface px-2 text-[11px] text-ink focus:border-accent/60 focus:outline-none"
            >
              {DEPTH_OPTIONS.map((value) => (
                <option key={value} value={value}>
                  {value} step{value === 1 ? "" : "s"}
                </option>
              ))}
            </select>
          </label>

          <span className="text-[10px] text-ink-faint">
            generation {repository.index_generation} · {formatCount(repository.file_count)} files
          </span>
        </div>

        <div className="mt-2 flex flex-wrap items-center gap-2">
          <div className="relative min-w-[240px] flex-1 sm:max-w-sm">
            <Icon
              name="search"
              className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-faint"
            />
            <input
              value={fileQuery}
              onChange={(event) => onFileQueryChange(event.target.value)}
              placeholder="Search for a file to analyze…"
              aria-label="Search impact file"
              spellCheck={false}
              autoComplete="off"
              className="h-8 w-full rounded-lg border border-line bg-canvas pl-8 pr-8 text-[11px] text-ink placeholder:text-ink-faint focus:border-accent/60 focus:outline-none"
            />
            {fileQuery ? (
              <button
                type="button"
                onClick={() => onFileQueryChange("")}
                aria-label="Clear impact file search"
                className="absolute right-1.5 top-1/2 flex size-5 -translate-y-1/2 items-center justify-center rounded text-ink-faint hover:text-ink"
              >
                <Icon name="close" className="size-3" />
              </button>
            ) : null}

            {fileQuery.trim().length >= 2 ? (
              <div className="absolute left-0 right-0 top-9 z-30 max-h-64 overflow-y-auto rounded-lg border border-line bg-surface p-1 shadow-xl shadow-black/40">
                {searching ? (
                  <p className="px-2 py-2 text-[11px] text-ink-faint">Searching…</p>
                ) : null}
                {searchError ? (
                  <p role="alert" className="px-2 py-2 text-[11px] text-danger">
                    {searchError}
                  </p>
                ) : null}
                {!searching && !searchError && fileResults.length === 0 ? (
                  <p className="px-2 py-2 text-[11px] text-ink-faint">No files match.</p>
                ) : null}
                {fileResults.map((result) => (
                  <button
                    key={result.path}
                    type="button"
                    onClick={() => selectFile(result.path)}
                    className="block w-full rounded-md px-2 py-1.5 text-left transition-colors hover:bg-surface-raised"
                  >
                    <span className="block truncate text-[11px] text-ink">{result.name}</span>
                    <span className="block truncate font-mono text-[10px] text-ink-faint">
                      {result.path}
                    </span>
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <SymbolSelect
            value={symbolId}
            symbols={symbols}
            total={symbolsTotal}
            loading={symbolsLoading}
            error={symbolsError ?? null}
            disabled={!path || loading}
            onChange={setSymbolId}
          />

          <Button
            onClick={() => void analyze(path, symbolId)}
            disabled={!path || loading || symbolsLoading}
          >
            <Icon name="branch" className="size-3.5" />
            {loading
              ? "Analyzing…"
              : symbolId
                ? "Analyze symbol impact"
                : "Analyze file impact"}
          </Button>
        </div>

        {path ? (
          <div className="mt-2 flex flex-wrap items-center gap-2 rounded-lg border border-line bg-canvas/40 px-2.5 py-1.5">
            <Badge tone="neutral">selected file</Badge>
            <span className="min-w-0 flex-1 break-all font-mono text-[10px] text-ink-muted">
              {path}
            </span>
            {symbolId ? <Badge tone="accent">symbol selected</Badge> : null}
            {symbolsTotal > 0 ? (
              <span className="text-[9px] text-ink-faint">
                {formatCount(symbolsTotal)} symbol{symbolsTotal === 1 ? "" : "s"}
              </span>
            ) : null}
          </div>
        ) : (
          <p className="mt-2 text-[10px] text-ink-faint">
            Choose a file from search, or open an impact link from the Architecture Map.
          </p>
        )}
      </Panel>

      {error ? (
        <p
          role="alert"
          className="flex flex-wrap items-center gap-2 rounded-panel border border-danger/30 bg-danger/10 px-4 py-2.5 text-xs text-danger"
        >
          <span className="min-w-0 flex-1">{error}</span>
          {path ? (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void analyze(path, symbolId)}
            >
              <Icon name="refresh" className="size-3.5" />
              Try again
            </Button>
          ) : null}
        </p>
      ) : null}

      {loading ? (
        <div className="space-y-4">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-[420px] w-full" />
          <div className="grid gap-4 xl:grid-cols-2">
            <Skeleton className="h-64 w-full" />
            <Skeleton className="h-64 w-full" />
          </div>
        </div>
      ) : !path ? (
        <Panel>
          <EmptyState
            icon={<Icon name="branch" className="size-5" />}
            title="Select a file to analyze"
            description="Impact analysis follows resolved local imports in reverse: files that import the selection, then files that import those files."
          />
        </Panel>
      ) : !report ? (
        <Panel className="p-5">
          <p className="text-sm text-ink">No impact report yet.</p>
          <p className="mt-1 text-[11px] text-ink-faint">
            Press <strong className="font-medium text-ink-muted">Analyze file impact</strong> to
            build the reverse dependency closure.
          </p>
        </Panel>
      ) : (
        <>
          <div
            role="status"
            className={cn(
              "flex flex-wrap items-center gap-2 rounded-panel border px-4 py-2.5 text-[11px]",
              stale || generationError
                ? "border-warn/30 bg-warn/10 text-warn"
                : "border-line bg-surface text-ink-muted",
            )}
          >
            <Badge tone={stale || generationError ? "warn" : "neutral"}>
              generation {report.generation}
            </Badge>
            <span className="min-w-0 flex-1">
              {stale
                ? "The repository was re-indexed after this report was generated. Refresh before relying on these results."
                : generationConfirmed
                  ? "Report matches the current repository generation."
                  : "Repository generation could not be verified."}
            </span>
            {stale ? (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void analyze(report.path, symbolId)}
                disabled={loading}
              >
                <Icon name="refresh" className="size-3.5" />
                Refresh report
              </Button>
            ) : (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => void checkGeneration()}
                disabled={checkingGeneration}
              >
                <Icon name="refresh" className="size-3.5" />
                {checkingGeneration ? "Checking…" : "Check for updates"}
              </Button>
            )}
          </div>

          {generationError ? (
            <p
              role="alert"
              className="flex flex-wrap items-center gap-2 rounded-panel border border-warn/25 bg-warn/10 px-4 py-2.5 text-[11px] text-warn"
            >
              <span className="min-w-0 flex-1">
                Could not verify the repository generation: {generationError}
              </span>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void checkGeneration()}
                disabled={checkingGeneration}
              >
                <Icon name="refresh" className="size-3.5" />
                Retry check
              </Button>
            </p>
          ) : null}

          <ImpactSummaryCards report={report} />

          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
            <Panel className="h-[560px] min-h-[420px] overflow-hidden">
              <ImpactGraph
                report={report}
                selectedNodeId={selectedNodeId}
                onSelectNode={(node) => setSelectedNodeId(node.id)}
              />
            </Panel>
            <Panel className="h-[560px] min-h-[420px] overflow-auto">
              <ImpactNodeDetails
                report={report}
                node={selectedNode}
                onAnalyze={analyzeAnother}
              />
            </Panel>
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <ImpactDependentList
              title="Direct dependents"
              description="Files that directly import the selected file. Resolved local imports only."
              items={report.direct_dependents}
              repoId={report.repo_id}
              emptyMessage="No resolved local files import this selection directly."
              onAnalyze={analyzeAnother}
              totalKnown={report.summary.direct_available}
              partial={report.summary.partial}
              testId="impact-direct-dependents"
            />
            <ImpactDependentList
              title="Indirect dependents"
              description="Files reached by following reverse imports beyond the first step."
              items={report.indirect_dependents}
              repoId={report.repo_id}
              emptyMessage="No indirect dependents were found within the selected depth."
              onAnalyze={analyzeAnother}
              partial={report.summary.partial}
            />
          </div>

          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
            <ImpactTestCandidates report={report} onAnalyze={analyzeAnother} />
            <div className="space-y-4">
              <Panel className="p-4">
                <h2 className="text-sm font-medium text-ink">Impact summary</h2>
                <dl className="mt-3 grid grid-cols-2 gap-2 text-[11px]">
                  {[
                    ["Affected files", formatCount(report.summary.affected_count)],
                    ["Direct available", formatCount(report.summary.direct_available)],
                    ["Maximum depth", formatCount(report.summary.max_depth_reached)],
                    ["Symbol-related direct", formatCount(report.summary.symbol_related_count)],
                  ].map(([label, value]) => (
                    <div key={label} className="rounded-lg border border-line bg-canvas/40 p-2.5">
                      <dt className="text-[9px] uppercase tracking-wide text-ink-faint">
                        {label}
                      </dt>
                      <dd className="mt-0.5 font-mono text-xs text-ink">{value}</dd>
                    </div>
                  ))}
                </dl>
                <p className="mt-3 text-[10px] leading-4 text-ink-faint">
                  {report.summary.ranking_note}
                </p>
              </Panel>
              <ImpactLimitations report={report} />
            </div>
          </div>
        </>
      )}
    </div>
  );
}
