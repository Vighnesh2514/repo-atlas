"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import { RepositorySelector } from "@/components/repositories/repository-selector";
import { RepositoryReadinessNotice } from "@/components/repositories/repository-readiness-notice";
import { RepositoryStatusBadge } from "@/components/repositories/repository-status";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/client";
import {
  getFunctionGraph,
  getFunctionImpact,
  listFunctions,
  type FunctionGraph,
  type FunctionGraphEdge,
  type FunctionImpact,
  type FunctionItem,
} from "@/lib/api/functions";
import { errorMessage, formatCount } from "@/lib/format";
import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";
import { cn } from "@/lib/utils/cn";

const LIST_LIMIT = 60;

function parseId(value: string | null): number | null {
  if (!value) return null;
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

function explorerHref(repoId: number, path: string, line: number) {
  const params = new URLSearchParams({
    repo: String(repoId),
    path,
    line: String(line),
  });
  return `/explorer?${params.toString()}`;
}

function CallRow({
  edge,
  direction,
  onSelect,
  repoId,
}: {
  edge: FunctionGraphEdge;
  direction: "caller" | "callee";
  onSelect: (id: number) => void;
  repoId: number;
}) {
  const counterpartId =
    direction === "caller" ? edge.source_symbol_id : edge.target_symbol_id;
  const counterpartName =
    direction === "caller" ? edge.source_name : edge.target_name;
  const counterpartQualname =
    direction === "caller" ? edge.source_qualname : edge.target_qualname;
  const counterpartPath =
    direction === "caller" ? edge.source_path : edge.target_path;
  const crossFile = edge.source_path !== edge.target_path;

  return (
    <li className="rounded-lg border border-line bg-canvas/40 p-2.5">
      <div className="flex items-start justify-between gap-2">
        <button
          type="button"
          onClick={() => onSelect(counterpartId)}
          className="min-w-0 text-left"
          aria-label={`Open ${counterpartQualname}`}
        >
          <span className="block truncate text-[12px] font-medium text-ink">
            {counterpartName}
          </span>
          <span className="block truncate font-mono text-[10px] text-ink-faint">
            {counterpartPath}:{edge.line}
          </span>
        </button>
        <span className="shrink-0 rounded border border-line px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-ink-faint">
          {edge.confidence}
        </span>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-ink-faint">
        <Link
          href={explorerHref(repoId, edge.source_path, edge.line)}
          className="inline-flex items-center gap-1 hover:text-ink"
        >
          <Icon name="code" className="size-3" />
          call at line {edge.line}
        </Link>
        {crossFile ? (
          <span className="text-warn">cross-file</span>
        ) : (
          <span>same file</span>
        )}
        <span className="font-mono">{edge.resolution}</span>
      </div>
    </li>
  );
}

export function FunctionsView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedRepo = parseId(searchParams.get("repo"));
  const requestedSymbol = parseId(searchParams.get("symbol"));
  const {
    repositories,
    repository,
    selectRepository,
    loading,
    error,
    refresh,
  } = useRepositorySelection(requestedRepo);

  const [query, setQuery] = useState("");
  const [functions, setFunctions] = useState<FunctionItem[]>([]);
  const [functionsTotal, setFunctionsTotal] = useState(0);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(requestedSymbol);
  const [graph, setGraph] = useState<FunctionGraph | null>(null);
  const [graphLoading, setGraphLoading] = useState(false);
  const [graphError, setGraphError] = useState<string | null>(null);
  const [depth, setDepth] = useState(1);
  const [direction, setDirection] = useState<"both" | "incoming" | "outgoing">("both");
  const [impact, setImpact] = useState<FunctionImpact | null>(null);
  const [impactLoading, setImpactLoading] = useState(false);
  const [impactError, setImpactError] = useState<string | null>(null);
  const [impactRequested, setImpactRequested] = useState(false);

  const repoId = repository?.id ?? null;

  useEffect(() => {
    const timer = setTimeout(() => {
      setSelectedId(requestedSymbol);
      setGraph(null);
      setImpact(null);
      setImpactRequested(false);
    }, 0);
    return () => clearTimeout(timer);
  }, [repoId, requestedSymbol]);

  useEffect(() => {
    if (repoId === null) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      setListLoading(true);
      setListError(null);
      listFunctions(repoId, { q: query.trim() || undefined, limit: LIST_LIMIT })
        .then((payload) => {
          if (cancelled) return;
          setFunctions(payload.functions);
          setFunctionsTotal(payload.total);
          setSelectedId((current) => current ?? payload.functions[0]?.id ?? null);
        })
        .catch((caught: unknown) => {
          if (!cancelled) setListError(errorMessage(caught));
        })
        .finally(() => {
          if (!cancelled) setListLoading(false);
        });
    }, query ? 250 : 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [repoId, query]);

  useEffect(() => {
    if (repoId === null || selectedId === null) {
      const timer = setTimeout(() => setGraph(null), 0);
      return () => clearTimeout(timer);
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      setGraphLoading(true);
      setGraphError(null);
      getFunctionGraph(repoId, selectedId, { depth, direction })
        .then((payload) => {
          if (!cancelled) setGraph(payload);
        })
        .catch((caught: unknown) => {
          if (cancelled) return;
          if (caught instanceof ApiError && caught.code === "function_not_found") {
            setSelectedId(null);
          }
          setGraphError(errorMessage(caught));
        })
        .finally(() => {
          if (!cancelled) setGraphLoading(false);
        });
    }, 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [repoId, selectedId, depth, direction]);

  const selectedFunction = useMemo(
    () => functions.find((item) => item.id === selectedId) ?? graph?.nodes.find((item) => item.id === selectedId) ?? null,
    [functions, graph, selectedId],
  );

  const callers = useMemo(
    () => (graph?.edges ?? []).filter((edge) => edge.target_symbol_id === selectedId),
    [graph, selectedId],
  );
  const callees = useMemo(
    () => (graph?.edges ?? []).filter((edge) => edge.source_symbol_id === selectedId),
    [graph, selectedId],
  );
  const transitive = useMemo(
    () => (graph?.nodes ?? []).filter((node) => node.depth > 1),
    [graph],
  );
  const unresolved = useMemo(
    () =>
      (graph?.unresolved_calls ?? []).filter(
        (item) => item.source_symbol_id === selectedId,
      ),
    [graph, selectedId],
  );

  const selectFunction = useCallback(
    (id: number) => {
      setSelectedId(id);
      setImpact(null);
      setImpactRequested(false);
      setImpactError(null);
      if (repoId === null) return;
      const params = new URLSearchParams(searchParams.toString());
      params.set("repo", String(repoId));
      params.set("symbol", String(id));
      router.replace(`/functions?${params.toString()}`, { scroll: false });
    },
    [repoId, router, searchParams],
  );

  const analyzeImpact = useCallback(() => {
    if (repoId === null || selectedId === null) return;
    setImpactLoading(true);
    setImpactError(null);
    setImpactRequested(true);
  }, [repoId, selectedId]);

  useEffect(() => {
    if (!impactRequested || repoId === null || selectedId === null) return;
    let cancelled = false;
    getFunctionImpact(repoId, selectedId, { depth: 5 })
      .then((payload) => {
        if (!cancelled) setImpact(payload);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setImpactError(errorMessage(caught));
      })
      .finally(() => {
        if (!cancelled) setImpactLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [impactRequested, repoId, selectedId]);

  const changeRepository = (nextId: number) => {
    selectRepository(nextId);
    const params = new URLSearchParams();
    params.set("repo", String(nextId));
    router.replace(`/functions?${params.toString()}`, { scroll: false });
  };

  if (loading && repositories.length === 0) {
    return (
      <Panel className="p-6">
        <Skeleton className="h-9 w-56" />
        <div className="mt-4 grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
          <Skeleton className="h-72 w-full" />
          <Skeleton className="h-72 w-full" />
        </div>
      </Panel>
    );
  }

  if (error) {
    return (
      <Panel className="p-6">
        <div role="alert" className="text-sm text-danger">
          {error}
        </div>
        <p className="mt-1 text-xs text-ink-faint">
          The repository list could not be loaded from the local API.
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
          icon={<Icon name="repositories" className="size-5" />}
          title="No repositories yet"
          description="Import and scan a repository before exploring its function call graph."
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
      <RepositoryReadinessNotice repository={repository} compact />
      <div className="flex flex-wrap items-center gap-3">
        <RepositorySelector
          repositories={repositories}
          value={repository.id}
          onChange={changeRepository}
          ariaLabel="Function graph repository"
        />
        <RepositoryStatusBadge status={repository.status} />
        <span className="text-[11px] text-ink-faint">
          {formatCount(repository.symbol_count)} symbols ·{" "}
          {formatCount(functionsTotal)} matching functions
        </span>
        {selectedFunction ? (
          <Link
            href={`/impact?repo=${repository.id}&path=${encodeURIComponent(selectedFunction.file_path)}`}
            className="ml-auto inline-flex items-center gap-1 text-[11px] text-ink-muted transition-colors hover:text-ink"
          >
            <Icon name="branch" className="size-3.5" />
            File impact
          </Link>
        ) : null}
      </div>

      <div className="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
        <Panel className="flex h-[70vh] min-h-[460px] flex-col overflow-hidden">
          <div className="border-b border-line p-2.5">
            <div className="relative">
              <Icon
                name="search"
                className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-faint"
              />
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search functions…"
                aria-label="Search functions"
                spellCheck={false}
                autoComplete="off"
                className="h-8 w-full rounded-lg border border-line bg-canvas pl-8 pr-2 text-[12px] text-ink placeholder:text-ink-faint focus:border-accent/60 focus:outline-none"
              />
            </div>
          </div>
          <div className="min-h-0 flex-1 overflow-auto p-2" aria-live="polite">
            {listLoading ? (
              <p className="px-2 py-3 text-[11px] text-ink-faint">Loading functions…</p>
            ) : null}
            {listError ? (
              <p role="alert" className="px-2 py-3 text-[11px] text-danger">
                {listError}
              </p>
            ) : null}
            {!listLoading && !listError && functions.length === 0 ? (
              <p className="px-2 py-3 text-[11px] text-ink-faint">
                No functions match this search.
              </p>
            ) : null}
            <ul className="space-y-0.5">
              {functions.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => selectFunction(item.id)}
                    aria-pressed={item.id === selectedId}
                    className={cn(
                      "w-full rounded-lg px-2 py-2 text-left transition-colors",
                      item.id === selectedId
                        ? "bg-surface-raised text-ink"
                        : "text-ink-muted hover:bg-surface-raised/70 hover:text-ink",
                    )}
                  >
                    <span className="flex items-center gap-1.5">
                      <span className="truncate text-[12px] font-medium">{item.name}</span>
                      <span className="rounded border border-line px-1 text-[9px] uppercase text-ink-faint">
                        {item.kind === "method" ? "method" : "fn"}
                      </span>
                    </span>
                    <span className="mt-0.5 block truncate font-mono text-[10px] text-ink-faint">
                      {item.file_path}:{item.start_line}
                    </span>
                    <span className="mt-1 flex gap-3 text-[10px] text-ink-faint">
                      <span>{formatCount(item.incoming_calls)} callers</span>
                      <span>{formatCount(item.outgoing_calls)} callees</span>
                      {item.unresolved_calls > 0 ? (
                        <span className="text-warn">
                          {formatCount(item.unresolved_calls)} unresolved
                        </span>
                      ) : null}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </Panel>

        <div className="space-y-4">
          {!selectedFunction ? (
            <Panel>
              <EmptyState
                icon={<Icon name="graph" className="size-5" />}
                title="Select a function"
                description="Choose a function to see its callers, callees and unresolved call sites."
              />
            </Panel>
          ) : (
            <>
              <Panel className="p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-[10px] uppercase tracking-[0.14em] text-ink-faint">
                      Function
                    </p>
                    <h2 className="mt-1 truncate text-lg font-semibold text-ink">
                      {selectedFunction.name}
                    </h2>
                    <p className="mt-0.5 truncate font-mono text-[11px] text-ink-faint">
                      {selectedFunction.qualname} · {selectedFunction.file_path}:
                      {selectedFunction.start_line}
                    </p>
                    {selectedFunction.signature ? (
                      <code className="mt-2 block truncate rounded border border-line bg-canvas/60 px-2 py-1 text-[11px] text-ink-muted">
                        {selectedFunction.signature}
                      </code>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      href={explorerHref(
                        repository.id,
                        selectedFunction.file_path,
                        selectedFunction.start_line,
                      )}
                      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-surface-raised px-3 text-xs text-ink transition-colors hover:bg-surface-hover"
                    >
                      <Icon name="code" className="size-3.5" />
                      Open source
                    </Link>
                    <Button
                      size="sm"
                      onClick={analyzeImpact}
                      disabled={impactLoading}
                    >
                      <Icon name="branch" className="size-3.5" />
                      {impactLoading ? "Analyzing…" : "Analyze call impact"}
                    </Button>
                  </div>
                </div>

                <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-3 text-[11px] text-ink-faint">
                  <label className="flex items-center gap-1.5">
                    <span>Depth</span>
                    <select
                      value={depth}
                      onChange={(event) => setDepth(Number(event.target.value))}
                      aria-label="Call graph depth"
                      className="h-7 rounded-md border border-line bg-surface px-1.5 text-[11px] text-ink"
                    >
                      <option value={1}>1</option>
                      <option value={2}>2</option>
                      <option value={3}>3</option>
                    </select>
                  </label>
                  <label className="flex items-center gap-1.5">
                    <span>Direction</span>
                    <select
                      value={direction}
                      onChange={(event) =>
                        setDirection(event.target.value as "both" | "incoming" | "outgoing")
                      }
                      aria-label="Call graph direction"
                      className="h-7 rounded-md border border-line bg-surface px-1.5 text-[11px] text-ink"
                    >
                      <option value="both">Both</option>
                      <option value="incoming">Callers</option>
                      <option value="outgoing">Callees</option>
                    </select>
                  </label>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setDepth(1);
                      setDirection("both");
                    }}
                  >
                    <Icon name="refresh" className="size-3.5" />
                    Focus function
                  </Button>
                  {graph?.meta.limited ? (
                    <span role="status" className="text-warn">
                      Result limited; narrow the depth or choose a leaf function.
                    </span>
                  ) : null}
                </div>
              </Panel>

              {graphError ? (
                <Panel className="p-4">
                  <p role="alert" className="text-xs text-danger">
                    {graphError}
                  </p>
                </Panel>
              ) : null}

              {graphLoading ? (
                <Panel className="p-4">
                  <p role="status" className="text-[11px] text-ink-faint">
                    Loading call graph…
                  </p>
                </Panel>
              ) : null}

              {!graphLoading && !graphError ? (
                <div className="grid gap-4 md:grid-cols-2">
                  <Panel className="p-4">
                    <div className="mb-3 flex items-center justify-between gap-2">
                      <h3 className="text-xs font-medium text-ink">Callers</h3>
                      <span className="text-[10px] text-ink-faint">
                        {formatCount(callers.length)} direct
                      </span>
                    </div>
                    {callers.length === 0 ? (
                      <p className="text-[11px] text-ink-faint">
                        No resolved callers. This may be an entry point or a dynamically
                        invoked function.
                      </p>
                    ) : (
                      <ul className="space-y-2">
                        {callers.map((edge) => (
                          <CallRow
                            key={edge.id}
                            edge={edge}
                            direction="caller"
                            onSelect={selectFunction}
                            repoId={repository.id}
                          />
                        ))}
                      </ul>
                    )}
                  </Panel>

                  <Panel className="p-4">
                    <div className="mb-3 flex items-center justify-between gap-2">
                      <h3 className="text-xs font-medium text-ink">Callees</h3>
                      <span className="text-[10px] text-ink-faint">
                        {formatCount(callees.length)} direct
                      </span>
                    </div>
                    {callees.length === 0 ? (
                      <p className="text-[11px] text-ink-faint">
                        No resolved outgoing calls.
                      </p>
                    ) : (
                      <ul className="space-y-2">
                        {callees.map((edge) => (
                          <CallRow
                            key={edge.id}
                            edge={edge}
                            direction="callee"
                            onSelect={selectFunction}
                            repoId={repository.id}
                          />
                        ))}
                      </ul>
                    )}
                  </Panel>
                </div>
              ) : null}

              {unresolved.length > 0 ? (
                <Panel className="p-4">
                  <div className="mb-2 flex items-center gap-2">
                    <h3 className="text-xs font-medium text-warn">Unresolved calls</h3>
                    <span className="text-[10px] text-ink-faint">
                      extracted, not treated as graph edges
                    </span>
                  </div>
                  <ul className="space-y-1.5">
                    {unresolved.map((call) => (
                      <li
                        key={call.id}
                        className="rounded-lg border border-warn/30 bg-warn/10 px-2.5 py-2 text-[11px]"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <code className="font-mono text-ink">{call.callee}</code>
                          <Link
                            href={explorerHref(repository.id, call.source_path, call.line)}
                            className="inline-flex items-center gap-1 text-[10px] text-ink-muted hover:text-ink"
                          >
                            line {call.line}
                          </Link>
                        </div>
                        <p className="mt-1 text-[10px] text-ink-faint">{call.reason}</p>
                      </li>
                    ))}
                  </ul>
                </Panel>
              ) : null}

              {transitive.length > 0 ? (
                <Panel className="p-4">
                  <h3 className="mb-2 text-xs font-medium text-ink">
                    Transitive neighbourhood
                  </h3>
                  <ul className="flex flex-wrap gap-2">
                    {transitive.map((node) => (
                      <li key={node.id}>
                        <button
                          type="button"
                          onClick={() => selectFunction(node.id)}
                          className="rounded-full border border-line bg-canvas/50 px-2.5 py-1 text-[11px] text-ink-muted hover:text-ink"
                        >
                          {node.name}
                          <span className="ml-1 text-[9px] text-ink-faint">
                            depth {node.depth}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </Panel>
              ) : null}

              {impactError ? (
                <Panel className="p-4">
                  <p role="alert" className="text-xs text-danger">
                    {impactError}
                  </p>
                </Panel>
              ) : null}

              {impact ? (
                <Panel className="p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h3 className="text-sm font-medium text-ink">Call impact</h3>
                      <p className="mt-0.5 text-[11px] text-ink-faint">
                        {impact.summary.direct_count} direct ·{" "}
                        {impact.summary.transitive_count} transitive ·{" "}
                        {impact.summary.affected_files} file(s). Static potential impact,
                        not proof of runtime failure.
                      </p>
                    </div>
                    <span className="rounded-full border border-line px-2 py-0.5 text-[10px] text-ink-faint">
                      depth {impact.depth}
                    </span>
                  </div>

                  {impact.affected_functions.length === 0 ? (
                    <p className="mt-3 text-[11px] text-ink-faint">
                      No resolved callers are affected by this function.
                    </p>
                  ) : (
                    <div className="mt-3 grid gap-3 md:grid-cols-2">
                      {(["direct_caller", "transitive_caller"] as const).map((kind) => {
                        const items = impact.affected_functions.filter(
                          (item) => item.relationship === kind,
                        );
                        if (items.length === 0) return null;
                        return (
                          <div key={kind}>
                            <h4 className="text-[10px] uppercase tracking-[0.12em] text-ink-faint">
                              {kind === "direct_caller" ? "Direct callers" : "Transitive callers"}
                            </h4>
                            <ul className="mt-1.5 space-y-1.5">
                              {items.map((item) => (
                                <li
                                  key={item.id}
                                  className="rounded-lg border border-line bg-canvas/40 p-2"
                                >
                                  <div className="flex items-start justify-between gap-2">
                                    <button
                                      type="button"
                                      onClick={() => selectFunction(item.id)}
                                      className="min-w-0 text-left"
                                    >
                                      <span className="block truncate text-[11px] font-medium text-ink">
                                        {item.name}
                                      </span>
                                      <span className="block truncate font-mono text-[10px] text-ink-faint">
                                        {item.file_path}:{item.call_site?.line ?? item.start_line}
                                      </span>
                                    </button>
                                    <span className="shrink-0 text-[9px] text-ink-faint">
                                      depth {item.depth}
                                    </span>
                                  </div>
                                  <p className="mt-1 text-[10px] text-ink-faint">
                                    {item.explanation}
                                  </p>
                                </li>
                              ))}
                            </ul>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  <div className="mt-3 border-t border-line pt-2">
                    <h4 className="text-[10px] uppercase tracking-[0.12em] text-ink-faint">
                      Affected files
                    </h4>
                    <ul className="mt-1 flex flex-wrap gap-2">
                      {impact.affected_files.map((path) => (
                        <li key={path}>
                          <Link
                            href={explorerHref(repository.id, path, 1)}
                            className="rounded border border-line px-2 py-1 font-mono text-[10px] text-ink-muted hover:text-ink"
                          >
                            {path}
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </div>
                  <ul className="mt-3 space-y-1 text-[10px] text-ink-faint">
                    {impact.limitations.map((limitation) => (
                      <li key={limitation}>{limitation}</li>
                    ))}
                  </ul>
                </Panel>
              ) : null}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
