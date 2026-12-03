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
  getFunctionTests,
  getGitTestImpact,
  getTest,
  listTests,
  type FunctionTests,
  type GitTestImpact,
  type Risk,
  type TestDetail,
  type TestItem,
  type TestRelation,
} from "@/lib/api/test-impact";
import { listFunctions, type FunctionItem } from "@/lib/api/functions";
import { errorMessage, formatCount } from "@/lib/format";
import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";
import { cn } from "@/lib/utils/cn";

type Mode = "tests" | "functions" | "git";

const RISK_TONE: Record<string, string> = {
  HIGH: "border-danger/40 bg-danger/10 text-danger",
  MEDIUM: "border-warn/40 bg-warn/10 text-warn",
  LOW: "border-ok/40 bg-ok/10 text-ok",
  INSUFFICIENT_EVIDENCE: "border-line bg-canvas/40 text-ink-muted",
};

function parseId(value: string | null): number | null {
  if (!value) return null;
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

function explorerHref(repoId: number, path: string, line: number) {
  const params = new URLSearchParams({ repo: String(repoId), path, line: String(line) });
  return `/explorer?${params.toString()}`;
}

function functionHref(repoId: number, symbolId: number) {
  return `/functions?repo=${repoId}&symbol=${symbolId}`;
}

function RiskBadge({ risk }: { risk: Risk }) {
  return (
    <span
      className={cn(
        "rounded-full border px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide",
        RISK_TONE[risk.level] ?? RISK_TONE.INSUFFICIENT_EVIDENCE,
      )}
    >
      {risk.level.replaceAll("_", " ")}
    </span>
  );
}

function Chain({ chain }: { chain: string[] }) {
  if (chain.length === 0) return null;
  return (
    <code className="mt-1 block break-words rounded border border-line bg-canvas/50 px-2 py-1 text-[10px] text-ink-muted">
      {chain.join("  →  ")}
    </code>
  );
}

function TestSummary({ test }: { test: TestItem }) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-[10px] text-ink-faint">
      <span className="rounded border border-line px-1.5 py-0.5 uppercase tracking-wide">
        {test.framework}
      </span>
      <span>{test.confidence}</span>
      <span className="font-mono">
        {test.path}:{test.start_line}
      </span>
      {test.unresolved_calls > 0 ? (
        <span className="text-warn">{test.unresolved_calls} unresolved call(s)</span>
      ) : null}
    </div>
  );
}

function TestButtons({
  repoId,
  tests,
  onSelect,
}: {
  repoId: number;
  tests: TestRelation[];
  onSelect: (id: string) => void;
}) {
  if (tests.length === 0) {
    return <p className="text-[11px] text-ink-faint">No tests in this group.</p>;
  }
  return (
    <ul className="space-y-2">
      {tests.map((test) => (
        <li key={test.id} className="rounded-lg border border-line bg-canvas/40 p-2.5">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <button
                type="button"
                onClick={() => onSelect(test.id)}
                className="block max-w-full truncate text-left text-[12px] font-medium text-ink hover:underline"
                aria-label={`Open test ${test.name}`}
              >
                {test.name}
              </button>
              <TestSummary test={test} />
            </div>
            <span className="shrink-0 rounded border border-line px-1.5 py-0.5 text-[9px] uppercase text-ink-faint">
              depth {test.depth}
            </span>
          </div>
          <Chain chain={test.chain} />
          {test.call_sites.length > 0 ? (
            <div className="mt-1 flex flex-wrap gap-2 text-[10px] text-ink-faint">
              <span>
                call line {test.call_sites[test.call_sites.length - 1]?.line}
              </span>
              <Link
                href={explorerHref(repoId, test.path, test.start_line)}
                className="inline-flex items-center gap-1 hover:text-ink"
              >
                <Icon name="code" className="size-3" />
                open test
              </Link>
              {test.affected_by && test.affected_by.length > 0 ? (
                <span>changed: {test.affected_by.join(", ")}</span>
              ) : null}
            </div>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export function TestImpactView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedRepo = parseId(searchParams.get("repo"));
  const requestedMode = searchParams.get("mode");
  const mode: Mode =
    requestedMode === "functions" || requestedMode === "git" ? requestedMode : "tests";
  const {
    repositories,
    repository,
    selectRepository,
    loading,
    error,
    refresh,
  } = useRepositorySelection(requestedRepo);

  const [selectedTestId, setSelectedTestId] = useState<string | null>(
    searchParams.get("test"),
  );
  const [selectedFunctionId, setSelectedFunctionId] = useState<number | null>(
    parseId(searchParams.get("function")),
  );
  const [query, setQuery] = useState("");
  const [tests, setTests] = useState<TestItem[]>([]);
  const [testsTotal, setTestsTotal] = useState(0);
  const [testsLoading, setTestsLoading] = useState(false);
  const [testsError, setTestsError] = useState<string | null>(null);
  const [testDetail, setTestDetail] = useState<TestDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [functionQuery, setFunctionQuery] = useState("");
  const [functions, setFunctions] = useState<FunctionItem[]>([]);
  const [functionsLoading, setFunctionsLoading] = useState(false);
  const [functionTests, setFunctionTests] = useState<FunctionTests | null>(null);
  const [functionTestsLoading, setFunctionTestsLoading] = useState(false);
  const [functionTestsError, setFunctionTestsError] = useState<string | null>(null);

  const [gitImpact, setGitImpact] = useState<GitTestImpact | null>(null);
  const [gitLoading, setGitLoading] = useState(false);
  const [gitError, setGitError] = useState<string | null>(null);

  const repoId = repository?.id ?? null;
  const selectedTest = useMemo(
    () => tests.find((item) => item.id === selectedTestId) ?? testDetail?.test ?? null,
    [tests, selectedTestId, testDetail],
  );
  const selectedFunction = useMemo(
    () =>
      functions.find((item) => item.id === selectedFunctionId) ??
      functionTests?.function ??
      null,
    [functions, selectedFunctionId, functionTests],
  );

  const navigate = useCallback(
    (updates: Record<string, string | null>) => {
      if (repoId === null) return;
      const params = new URLSearchParams(searchParams.toString());
      params.set("repo", String(repoId));
      if ("test" in updates) setSelectedTestId(updates.test);
      if ("function" in updates) {
        setSelectedFunctionId(updates.function ? Number(updates.function) : null);
      }
      for (const [key, value] of Object.entries(updates)) {
        if (value === null) params.delete(key);
        else params.set(key, value);
      }
      router.replace(`/tests?${params.toString()}`, { scroll: false });
    },
    [repoId, router, searchParams],
  );

  useEffect(() => {
    const timer = setTimeout(() => {
      setTests([]);
      setTestsTotal(0);
      setTestDetail(null);
      setSelectedTestId(null);
      setSelectedFunctionId(null);
      setFunctions([]);
      setFunctionTests(null);
      setGitImpact(null);
    }, 0);
    return () => clearTimeout(timer);
  }, [repoId]);

  useEffect(() => {
    const timer = setTimeout(() => {
      setSelectedTestId(searchParams.get("test"));
      setSelectedFunctionId(parseId(searchParams.get("function")));
    }, 0);
    return () => clearTimeout(timer);
  }, [searchParams]);

  useEffect(() => {
    if (repoId === null || mode !== "tests") return;
    let cancelled = false;
    const timer = setTimeout(() => {
      setTestsLoading(true);
      setTestsError(null);
      listTests(repoId, { q: query.trim() || undefined, limit: 100 })
        .then((payload) => {
          if (cancelled) return;
          setTests(payload.tests);
          setTestsTotal(payload.total);
        })
        .catch((caught: unknown) => {
          if (!cancelled) setTestsError(errorMessage(caught));
        })
        .finally(() => {
          if (!cancelled) setTestsLoading(false);
        });
    }, query ? 250 : 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [repoId, mode, query]);

  useEffect(() => {
    if (repoId === null || !selectedTestId || mode !== "tests") return;
    let cancelled = false;
    const timer = setTimeout(() => {
      setDetailLoading(true);
      setDetailError(null);
      getTest(repoId, selectedTestId)
        .then((payload) => {
          if (!cancelled) setTestDetail(payload);
        })
        .catch((caught: unknown) => {
          if (!cancelled) setDetailError(errorMessage(caught));
        })
        .finally(() => {
          if (!cancelled) setDetailLoading(false);
        });
    }, 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [repoId, selectedTestId, mode]);

  useEffect(() => {
    if (repoId === null || mode !== "functions") return;
    let cancelled = false;
    const timer = setTimeout(() => {
      setFunctionsLoading(true);
      listFunctions(repoId, { q: functionQuery.trim() || undefined, limit: 100 })
        .then((payload) => {
          if (!cancelled) setFunctions(payload.functions);
        })
        .catch(() => {
          if (!cancelled) setFunctions([]);
        })
        .finally(() => {
          if (!cancelled) setFunctionsLoading(false);
        });
    }, functionQuery ? 250 : 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [repoId, mode, functionQuery]);

  useEffect(() => {
    if (repoId === null || selectedFunctionId === null || mode !== "functions") return;
    let cancelled = false;
    const timer = setTimeout(() => {
      setFunctionTestsLoading(true);
      setFunctionTestsError(null);
      getFunctionTests(repoId, selectedFunctionId)
        .then((payload) => {
          if (!cancelled) setFunctionTests(payload);
        })
        .catch((caught: unknown) => {
          if (!cancelled) {
            if (caught instanceof ApiError && caught.code === "function_not_found") {
              navigate({ function: null });
            }
            setFunctionTestsError(errorMessage(caught));
          }
        })
        .finally(() => {
          if (!cancelled) setFunctionTestsLoading(false);
        });
    }, 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [repoId, selectedFunctionId, mode, navigate]);

  const analyzeGit = useCallback(() => {
    if (repoId === null) return;
    setGitLoading(true);
    setGitError(null);
    getGitTestImpact(repoId)
      .then((payload) => setGitImpact(payload))
      .catch((caught: unknown) => setGitError(errorMessage(caught)))
      .finally(() => setGitLoading(false));
  }, [repoId]);

  const changeRepository = (nextId: number) => {
    selectRepository(nextId);
    router.replace(`/tests?repo=${nextId}`, { scroll: false });
  };

  if (loading && repositories.length === 0) {
    return (
      <Panel className="p-6">
        <Skeleton className="h-9 w-56" />
        <Skeleton className="mt-4 h-24 w-full" />
        <Skeleton className="mt-4 h-[420px] w-full" />
      </Panel>
    );
  }

  if (error) {
    return (
      <Panel className="p-6">
        <div role="alert" className="text-sm text-danger">
          {error}
        </div>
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
          description="Import and scan a repository before analyzing test impact."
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
          ariaLabel="Test impact repository"
        />
        <RepositoryStatusBadge status={repository.status} />
        <span className="text-[11px] text-ink-faint">
          {formatCount(testsTotal)} discovered tests · static potential coverage
        </span>
      </div>

      <div role="tablist" aria-label="Test impact mode" className="flex flex-wrap gap-1">
        {(
          [
            ["tests", "Tests"],
            ["functions", "Function impact"],
            ["git", "Git changes"],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={mode === value}
            onClick={() => navigate({ mode: value })}
            className={cn(
              "rounded-lg px-3 py-1.5 text-[11px] font-medium transition-colors",
              mode === value
                ? "bg-surface-raised text-ink"
                : "text-ink-faint hover:bg-surface-raised/70 hover:text-ink",
            )}
          >
            {label}
          </button>
        ))}
      </div>

      {mode === "tests" ? (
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
                  placeholder="Search tests…"
                  aria-label="Search tests"
                  className="h-8 w-full rounded-lg border border-line bg-canvas pl-8 pr-2 text-[12px] text-ink placeholder:text-ink-faint focus:border-accent/60 focus:outline-none"
                />
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-auto p-2" aria-live="polite">
              {testsLoading ? (
                <p className="px-2 py-3 text-[11px] text-ink-faint">Discovering tests…</p>
              ) : null}
              {testsError ? (
                <p role="alert" className="px-2 py-3 text-[11px] text-danger">
                  {testsError}
                </p>
              ) : null}
              {!testsLoading && !testsError && tests.length === 0 ? (
                <p className="px-2 py-3 text-[11px] text-ink-faint">
                  No tests were discovered. Test discovery uses naming conventions and
                  explicit `describe`/`it`/`test` declarations.
                </p>
              ) : null}
              <ul className="space-y-0.5">
                {tests.map((test) => (
                  <li key={test.id}>
                    <button
                      type="button"
                      aria-pressed={test.id === selectedTestId}
                      aria-label={`Open test ${test.name}`}
                      onClick={() => navigate({ test: test.id })}
                      className={cn(
                        "w-full rounded-lg px-2 py-2 text-left transition-colors",
                        test.id === selectedTestId
                          ? "bg-surface-raised text-ink"
                          : "text-ink-muted hover:bg-surface-raised/70 hover:text-ink",
                      )}
                    >
                      <span className="block truncate text-[12px] font-medium">
                        {test.name}
                      </span>
                      <span className="mt-0.5 block truncate font-mono text-[10px] text-ink-faint">
                        {test.path}:{test.start_line}
                      </span>
                      <span className="mt-1 flex flex-wrap gap-2 text-[10px] text-ink-faint">
                        <span>{test.framework}</span>
                        <span>{formatCount(test.direct_function_count)} direct</span>
                        <span>{formatCount(test.function_count)} reachable</span>
                        {test.unresolved_calls > 0 ? (
                          <span className="text-warn">
                            {formatCount(test.unresolved_calls)} unresolved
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
            {!selectedTest ? (
              <Panel>
                <EmptyState
                  icon={<Icon name="sparkles" className="size-5" />}
                  title="Select a test"
                  description="Inspect the production functions a test may exercise and why."
                />
              </Panel>
            ) : (
              <>
                <Panel className="p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-[10px] uppercase tracking-[0.14em] text-ink-faint">
                        Test
                      </p>
                      <h2 className="mt-1 truncate text-lg font-semibold text-ink">
                        {selectedTest.name}
                      </h2>
                      <p className="mt-0.5 truncate font-mono text-[11px] text-ink-faint">
                        {selectedTest.qualname}
                      </p>
                      <TestSummary test={selectedTest} />
                    </div>
                    <Link
                      href={explorerHref(
                        repository.id,
                        selectedTest.path,
                        selectedTest.start_line,
                      )}
                      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-surface-raised px-3 text-xs text-ink hover:bg-surface-hover"
                    >
                      <Icon name="code" className="size-3.5" />
                      Open test
                    </Link>
                  </div>
                  <p className="mt-3 border-t border-line pt-2 text-[11px] text-ink-faint">
                    {selectedTest.reason}
                  </p>
                </Panel>

                {detailLoading ? (
                  <Panel className="p-4">
                    <p role="status" className="text-[11px] text-ink-faint">
                      Mapping test calls…
                    </p>
                  </Panel>
                ) : null}
                {detailError ? (
                  <Panel className="p-4">
                    <p role="alert" className="text-xs text-danger">
                      {detailError}
                    </p>
                  </Panel>
                ) : null}
                {testDetail ? (
                  <div className="grid gap-4 md:grid-cols-2">
                    {(["direct", "transitive"] as const).map((kind) => {
                      const items = testDetail.functions.filter((item) =>
                        kind === "direct" ? item.direct : !item.direct,
                      );
                      return (
                        <Panel key={kind} className="p-4">
                          <h3 className="mb-2 text-xs font-medium text-ink">
                            {kind === "direct"
                              ? "Directly exercised functions"
                              : "Transitively reached functions"}
                          </h3>
                          {items.length === 0 ? (
                            <p className="text-[11px] text-ink-faint">
                              No {kind} production functions were resolved.
                            </p>
                          ) : (
                            <ul className="space-y-2">
                              {items.map((item) => (
                                <li
                                  key={`${item.id}:${item.depth}`}
                                  className="rounded-lg border border-line bg-canvas/40 p-2.5"
                                >
                                  <div className="flex items-start justify-between gap-2">
                                    <Link
                                      href={functionHref(repository.id, item.id)}
                                      className="min-w-0"
                                    >
                                      <span className="block truncate text-[12px] font-medium text-ink">
                                        {item.name}
                                      </span>
                                      <span className="block truncate font-mono text-[10px] text-ink-faint">
                                        {item.file_path}:{item.start_line}
                                      </span>
                                    </Link>
                                    <span className="shrink-0 text-[9px] uppercase text-ink-faint">
                                      {item.kind} · depth {item.depth}
                                    </span>
                                  </div>
                                  <Chain chain={item.chain} />
                                </li>
                              ))}
                            </ul>
                          )}
                        </Panel>
                      );
                    })}
                  </div>
                ) : null}
              </>
            )}
          </div>
        </div>
      ) : null}

      {mode === "functions" ? (
        <div className="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
          <Panel className="flex h-[70vh] min-h-[460px] flex-col overflow-hidden">
            <div className="border-b border-line p-2.5">
              <input
                value={functionQuery}
                onChange={(event) => setFunctionQuery(event.target.value)}
                placeholder="Search functions…"
                aria-label="Search functions for test impact"
                className="h-8 w-full rounded-lg border border-line bg-canvas px-2 text-[12px] text-ink placeholder:text-ink-faint focus:border-accent/60 focus:outline-none"
              />
            </div>
            <div className="min-h-0 flex-1 overflow-auto p-2" aria-live="polite">
              {functionsLoading ? (
                <p className="px-2 py-3 text-[11px] text-ink-faint">Loading functions…</p>
              ) : null}
              <ul className="space-y-0.5">
                {functions.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      aria-pressed={item.id === selectedFunctionId}
                      onClick={() =>
                        navigate({ mode: "functions", function: String(item.id), test: null })
                      }
                      className={cn(
                        "w-full rounded-lg px-2 py-2 text-left transition-colors",
                        item.id === selectedFunctionId
                          ? "bg-surface-raised text-ink"
                          : "text-ink-muted hover:bg-surface-raised/70 hover:text-ink",
                      )}
                    >
                      <span className="block truncate text-[12px] font-medium">
                        {item.name}
                      </span>
                      <span className="mt-0.5 block truncate font-mono text-[10px] text-ink-faint">
                        {item.file_path}:{item.start_line}
                      </span>
                      <span className="mt-1 block text-[10px] text-ink-faint">
                        {item.incoming_calls} callers · {item.outgoing_calls} callees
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
                  icon={<Icon name="branch" className="size-5" />}
                  title="Select a production function"
                  description="See which discovered tests may exercise it and why."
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
                    </div>
                    <Link
                      href={functionHref(repository.id, selectedFunction.id)}
                      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-surface-raised px-3 text-xs text-ink hover:bg-surface-hover"
                    >
                      <Icon name="graph" className="size-3.5" />
                      Call graph
                    </Link>
                  </div>
                </Panel>
                {functionTestsLoading ? (
                  <Panel className="p-4">
                    <p role="status" className="text-[11px] text-ink-faint">
                      Finding potentially affected tests…
                    </p>
                  </Panel>
                ) : null}
                {functionTestsError ? (
                  <Panel className="p-4">
                    <p role="alert" className="text-xs text-danger">
                      {functionTestsError}
                    </p>
                  </Panel>
                ) : null}
                {functionTests ? (
                  <>
                    <Panel className="p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <h3 className="text-sm font-medium text-ink">Change risk</h3>
                          <p className="mt-0.5 text-[11px] text-ink-faint">
                            Deterministic static signal, not a defect probability.
                          </p>
                        </div>
                        <RiskBadge risk={functionTests.risk} />
                      </div>
                      <p className="mt-2 text-[11px] text-ink-muted">
                        {functionTests.risk.explanation}
                      </p>
                      <ul className="mt-2 flex flex-wrap gap-2 text-[10px] text-ink-faint">
                        {functionTests.risk.factors.map((factor) => (
                          <li key={factor} className="rounded border border-line px-2 py-1">
                            {factor}
                          </li>
                        ))}
                      </ul>
                    </Panel>
                    <Panel className="p-4">
                      <h3 className="mb-2 text-xs font-medium text-ink">
                        Potentially affected tests ({formatCount(functionTests.total)})
                      </h3>
                      <TestButtons
                        repoId={repository.id}
                        tests={functionTests.tests}
                        onSelect={(id) => navigate({ mode: "tests", test: id })}
                      />
                    </Panel>
                  </>
                ) : null}
              </>
            )}
          </div>
        </div>
      ) : null}

      {mode === "git" ? (
        <div className="space-y-4">
          <Panel className="flex flex-wrap items-center justify-between gap-3 p-4">
            <div>
              <h2 className="text-sm font-medium text-ink">Current Git changes</h2>
              <p className="mt-0.5 text-[11px] text-ink-faint">
                Read-only comparison of the working tree with HEAD. Tests are never executed.
              </p>
            </div>
            <Button onClick={analyzeGit} disabled={gitLoading}>
              <Icon name="refresh" className="size-3.5" />
              {gitLoading ? "Analyzing…" : "Analyze changes"}
            </Button>
          </Panel>
          {gitError ? (
            <Panel className="p-4">
              <p role="alert" className="text-xs text-danger">
                {gitError}
              </p>
            </Panel>
          ) : null}
          {gitLoading ? (
            <Panel className="p-4">
              <p role="status" className="text-[11px] text-ink-faint">
                Comparing changed functions with discovered tests…
              </p>
            </Panel>
          ) : null}
          {gitImpact ? (
            <>
              <Panel className="p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-sm font-medium text-ink">Overall change risk</h3>
                    <p className="mt-0.5 text-[11px] text-ink-faint">
                      {String(gitImpact.freshness.state ?? "unknown")} ·{" "}
                      {formatCount(gitImpact.summary.changed_function_count)} changed function(s) ·{" "}
                      {formatCount(gitImpact.summary.affected_test_count)} affected test(s)
                    </p>
                  </div>
                  <span
                    className={cn(
                      "rounded-full border px-2.5 py-1 text-[10px] font-medium uppercase",
                      RISK_TONE[gitImpact.summary.overall_risk] ??
                        RISK_TONE.INSUFFICIENT_EVIDENCE,
                    )}
                  >
                    {gitImpact.summary.overall_risk.replaceAll("_", " ")}
                  </span>
                </div>
                {gitImpact.uncovered_functions.length > 0 ? (
                  <p className="mt-2 text-[11px] text-warn">
                    {gitImpact.uncovered_functions.length} changed function(s) have no detected
                    tests.
                  </p>
                ) : null}
              </Panel>

              <div className="grid gap-4 md:grid-cols-2">
                <Panel className="p-4">
                  <h3 className="mb-2 text-xs font-medium text-ink">Changed functions</h3>
                  {gitImpact.changed_functions.length === 0 ? (
                    <p className="text-[11px] text-ink-faint">
                      No function-level changes were detected.
                    </p>
                  ) : (
                    <ul className="space-y-2">
                      {gitImpact.changed_functions.map((item) => (
                        <li
                          key={`${item.path}:${item.qualname}:${item.change}`}
                          className="rounded-lg border border-line bg-canvas/40 p-2.5"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="min-w-0">
                              {item.symbol_id ? (
                                <Link
                                  href={functionHref(repository.id, item.symbol_id)}
                                  className="block truncate text-[12px] font-medium text-ink"
                                >
                                  {item.name}
                                </Link>
                              ) : (
                                <span className="block truncate text-[12px] font-medium text-ink">
                                  {item.name}
                                </span>
                              )}
                              <span className="block truncate font-mono text-[10px] text-ink-faint">
                                {item.path}:{item.start_line} · {item.change}
                              </span>
                            </div>
                            <RiskBadge risk={item.risk} />
                          </div>
                          <p className="mt-1 text-[10px] text-ink-faint">
                            {item.risk.explanation}
                          </p>
                        </li>
                      ))}
                    </ul>
                  )}
                </Panel>
                <Panel className="p-4">
                  <h3 className="mb-2 text-xs font-medium text-ink">
                    Prioritized tests
                  </h3>
                  <TestButtons
                    repoId={repository.id}
                    tests={gitImpact.tests}
                    onSelect={(id) => navigate({ mode: "tests", test: id })}
                  />
                </Panel>
              </div>

              {gitImpact.uncovered_functions.length > 0 ? (
                <Panel className="p-4">
                  <h3 className="mb-2 text-xs font-medium text-warn">
                    Changed functions without detected tests
                  </h3>
                  <ul className="flex flex-wrap gap-2">
                    {gitImpact.uncovered_functions.map((item) => (
                      <li
                        key={`${item.file_path}:${item.qualname}`}
                        className="rounded border border-warn/30 bg-warn/10 px-2 py-1 text-[10px] text-ink-muted"
                      >
                        <span className="font-mono">
                          {item.file_path}:{item.name}
                        </span>
                      </li>
                    ))}
                  </ul>
                </Panel>
              ) : null}

              <Panel className="p-4">
                <h3 className="mb-1 text-xs font-medium text-ink">Limitations</h3>
                <ul className="space-y-1 text-[10px] text-ink-faint">
                  {gitImpact.limitations.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </Panel>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
