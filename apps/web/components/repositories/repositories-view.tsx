"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ImportForm } from "@/components/repositories/import-form";
import { RepositoryCard } from "@/components/repositories/repository-card";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/client";
import {
  cancelScan,
  deleteRepository,
  getScanProgress,
  getScanStatus,
  isStaleRun,
  startScan,
  type RepositorySummary,
  type ScanProgress,
  type ScanRun,
} from "@/lib/api/repos";
import { errorMessage } from "@/lib/format";
import { useRepositories } from "@/lib/hooks/use-repositories";

const POLL_INTERVAL_MS = 700;
const MAX_POLLS = 900; // ~10 minutes; scanning a huge repo should still finish sooner.
const TERMINAL_STATUSES = new Set<ScanRun["status"]>(["completed", "failed", "cancelled"]);

export function RepositoriesView() {
  const { repositories, loading, error, refresh } = useRepositories();
  const [runs, setRuns] = useState<Record<number, ScanRun | null>>({});
  const [progress, setProgress] = useState<Record<number, ScanProgress | null>>({});
  const [activeRunIds, setActiveRunIds] = useState<Record<number, number>>({});
  const [cancelling, setCancelling] = useState<Record<number, boolean>>({});
  const [actionError, setActionError] = useState<string | null>(null);
  const polling = useRef<Set<number>>(new Set());
  // Latest known run id per repository, used to cancel an exact run and to
  // ignore delayed responses from superseded runs.
  const runIds = useRef<Record<number, number>>({});
  // Mirror of the rendered runs so a late response can never downgrade a
  // terminal run for the same id back to running.
  const runsRef = useRef<Record<number, ScanRun | null>>({});
  const cancellingRun = useRef<Record<number, boolean>>({});
  // Repositories whose latest run has already been loaded once, so terminal
  // notices (cancelled/failed/truncated) survive a reload without polling every
  // idle repository on each list refresh.
  const loadedRuns = useRef<Set<number>>(new Set());
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const applyRun = useCallback((repoId: number, run: ScanRun | null) => {
    if (isStaleRun(runIds.current[repoId], run)) {
      return false;
    }
    const previousRun = runsRef.current[repoId];
    if (
      run &&
      previousRun &&
      previousRun.id === run.id &&
      TERMINAL_STATUSES.has(previousRun.status) &&
      !TERMINAL_STATUSES.has(run.status)
    ) {
      return false;
    }
    if (run) {
      const previousId = runIds.current[repoId];
      if (previousId !== undefined && run.id > previousId) {
        // A newer scan replaced the one we were cancelling; never keep showing
        // the old run's cancelling state.
        cancellingRun.current[repoId] = false;
        setCancelling((previous) => ({ ...previous, [repoId]: false }));
      }
      runIds.current[repoId] = run.id;
      setActiveRunIds((previous) => ({ ...previous, [repoId]: run.id }));
    }
    runsRef.current[repoId] = run;
    setRuns((previous) => ({ ...previous, [repoId]: run }));
    return true;
  }, []);

  const applyProgress = useCallback((repoId: number, live: ScanProgress | null) => {
    if (!live) {
      return;
    }
    const known = runIds.current[repoId];
    if (known !== undefined && live.run_id < known) {
      return;
    }
    setProgress((previous) => ({ ...previous, [repoId]: live }));
  }, []);

  const pollScan = useCallback(
    async (repoId: number) => {
      if (polling.current.has(repoId)) {
        return;
      }
      polling.current.add(repoId);
      try {
        for (let attempt = 0; attempt < MAX_POLLS; attempt += 1) {
          if (!alive.current) {
            return;
          }
          // Status drives completion; progress is best-effort telemetry and
          // must never break or delay the terminal transition.
          const [runResult, progressResult] = await Promise.allSettled([
            getScanStatus(repoId),
            getScanProgress(repoId),
          ]);
          if (!alive.current) {
            return;
          }
          if (runResult.status === "rejected") {
            throw runResult.reason;
          }
          const run = runResult.value;
          const applied = applyRun(repoId, run);
          if (progressResult.status === "fulfilled") {
            applyProgress(repoId, progressResult.value);
          }

          if (applied && run && TERMINAL_STATUSES.has(run.status)) {
            cancellingRun.current[repoId] = false;
            setCancelling((previous) => ({ ...previous, [repoId]: false }));
            await refresh();
            return;
          }
          await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
        }
      } catch (caught) {
        if (alive.current) {
          setActionError(errorMessage(caught));
        }
      } finally {
        polling.current.delete(repoId);
      }
    },
    [applyProgress, applyRun, refresh],
  );

  const refreshScan = useCallback(
    async (repoId: number) => {
      try {
        const [run, live] = await Promise.all([
          getScanStatus(repoId),
          getScanProgress(repoId).catch(() => null),
        ]);
        if (alive.current) {
          applyRun(repoId, run);
          applyProgress(repoId, live);
        }
      } catch {
        // Background reconciliation is best effort: a missing or unavailable
        // scan does not warrant a page-level action error.
      }
    },
    [applyProgress, applyRun],
  );

  // Load the latest run once per repository after the list arrives, so a
  // cancelled or failed scan is still explained after a reload.
  useEffect(() => {
    const pending = repositories.filter(
      (repository) =>
        repository.status !== "new" && !loadedRuns.current.has(repository.id),
    );
    if (pending.length === 0) {
      return;
    }
    const timer = setTimeout(() => {
      for (const repository of pending) {
        loadedRuns.current.add(repository.id);
        void refreshScan(repository.id);
      }
    }, 0);
    return () => clearTimeout(timer);
  }, [repositories, refreshScan]);

  // Resume polling after a reload while a repository is still indexing.
  // Deferred to a timer so no state is written during the effect itself.
  useEffect(() => {
    const indexing = repositories.filter((repository) => repository.status === "indexing");
    if (indexing.length === 0) {
      return;
    }
    const timer = setTimeout(() => {
      for (const repository of indexing) {
        void pollScan(repository.id);
      }
    }, 0);
    return () => clearTimeout(timer);
  }, [repositories, pollScan]);

  const handleScan = useCallback(
    async (repository: RepositorySummary) => {
      setActionError(null);
      try {
        const started = await startScan(repository.id);
        // Track the exact run id returned for this scan; never reuse an older
        // one when cancelling.
        runIds.current[repository.id] = started.run_id;
        setProgress((previous) => ({ ...previous, [repository.id]: null }));
        setActiveRunIds((previous) => ({ ...previous, [repository.id]: started.run_id }));
        cancellingRun.current[repository.id] = false;
        setCancelling((previous) => ({ ...previous, [repository.id]: false }));
        await refresh();
        void pollScan(repository.id);
      } catch (caught) {
        setActionError(errorMessage(caught));
      }
    },
    [pollScan, refresh],
  );

  const handleCancel = useCallback(
    async (repository: RepositorySummary) => {
      const repoId = repository.id;
      const runId = runIds.current[repoId] ?? runs[repoId]?.id;
      if (!runId || cancellingRun.current[repoId]) {
        return;
      }
      cancellingRun.current[repoId] = true;
      setCancelling((previous) => ({ ...previous, [repoId]: true }));
      setActionError(null);
      try {
        await cancelScan(repoId, runId);
        // A newer scan may have replaced this one while the request was in
        // flight; never apply the old response to the new run.
        if (runIds.current[repoId] === runId) {
          void pollScan(repoId);
        }
      } catch (caught) {
        if (runIds.current[repoId] !== runId) {
          return;
        }
        cancellingRun.current[repoId] = false;
        setCancelling((previous) => ({ ...previous, [repoId]: false }));
        if (caught instanceof ApiError) {
          if (caught.code === "scan_cancellation_too_late") {
            setActionError(
              "The scan is finishing and can no longer be cancelled. Waiting for its result.",
            );
            void pollScan(repoId);
            return;
          }
          if (caught.code === "stale_scan_run") {
            setActionError("That scan is no longer current. Refreshing scan status.");
            await refreshScan(repoId);
            return;
          }
          if (caught.code === "no_active_scan") {
            setActionError("No active scan to cancel. Refreshing scan status.");
            await refreshScan(repoId);
            return;
          }
          if (caught.code === "repository_not_found") {
            setActionError("The repository no longer exists.");
            await refresh();
            return;
          }
        }
        // Network or unexpected failure: report it and allow a safe retry.
        setActionError(errorMessage(caught));
      }
    },
    [pollScan, refresh, refreshScan, runs],
  );

  const handleImported = useCallback(
    async (repository: RepositorySummary) => {
      await refresh();
      await handleScan(repository);
    },
    [handleScan, refresh],
  );

  const handleDelete = useCallback(
    async (repository: RepositorySummary) => {
      setActionError(null);
      try {
        await deleteRepository(repository.id);
        setRuns((previous) => {
          const next = { ...previous };
          delete next[repository.id];
          return next;
        });
        delete runIds.current[repository.id];
        delete runsRef.current[repository.id];
        delete cancellingRun.current[repository.id];
        loadedRuns.current.delete(repository.id);
        setProgress((previous) => {
          const next = { ...previous };
          delete next[repository.id];
          return next;
        });
        setActiveRunIds((previous) => {
          const next = { ...previous };
          delete next[repository.id];
          return next;
        });
        setCancelling((previous) => {
          const next = { ...previous };
          delete next[repository.id];
          return next;
        });
        await refresh();
      } catch (caught) {
        setActionError(errorMessage(caught));
      }
    },
    [refresh],
  );

  return (
    <div className="space-y-6">
      <Panel className="p-5">
        <div className="mb-4 flex items-start justify-between gap-4">
          <div>
            <h2 className="text-sm font-medium text-ink">Import a repository</h2>
            <p className="mt-0.5 text-[11px] text-ink-faint">
              Register a local folder, then scan its structure.
            </p>
          </div>
          <span className="rounded-full border border-line px-2.5 py-0.5 text-[11px] text-ink-faint">
            Read-only
          </span>
        </div>
        <ImportForm onImported={(repository) => void handleImported(repository)} />
      </Panel>

      {actionError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-panel border border-danger/30 bg-danger/10 px-4 py-3 text-xs text-danger"
        >
          <span>{actionError}</span>
          <Button variant="ghost" size="sm" onClick={() => setActionError(null)}>
            Dismiss
          </Button>
        </div>
      ) : null}

      {error ? (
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
      ) : null}

      {loading && repositories.length === 0 ? (
        <div className="grid gap-4 xl:grid-cols-2">
          <Panel className="p-5">
            <Skeleton className="h-4 w-1/3" />
            <Skeleton className="mt-3 h-3 w-2/3" />
            <Skeleton className="mt-6 h-10 w-full" />
          </Panel>
          <Panel className="p-5">
            <Skeleton className="h-4 w-1/3" />
            <Skeleton className="mt-3 h-3 w-2/3" />
            <Skeleton className="mt-6 h-10 w-full" />
          </Panel>
        </div>
      ) : null}

      {!loading && !error && repositories.length === 0 ? (
        <Panel>
          <EmptyState
            icon={<Icon name="repositories" className="size-5" />}
            title="No repositories registered"
            description="Paste an absolute path above, or browse to a folder. RepoAtlas indexes structure only — it never modifies your files."
          />
        </Panel>
      ) : null}

      {repositories.length > 0 ? (
        <div className="grid gap-4 xl:grid-cols-2">
          {repositories.map((repository) => (
            <RepositoryCard
              key={repository.id}
              repository={repository}
              run={runs[repository.id]}
              progress={progress[repository.id] ?? null}
              canCancel={Boolean(activeRunIds[repository.id])}
              cancelling={Boolean(cancelling[repository.id])}
              onScan={(target) => void handleScan(target)}
              onCancel={(target) => void handleCancel(target)}
              onDelete={(target) => void handleDelete(target)}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}
