"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ImportForm } from "@/components/repositories/import-form";
import { RepositoryCard } from "@/components/repositories/repository-card";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import {
  deleteRepository,
  getScanStatus,
  startScan,
  type RepositorySummary,
  type ScanRun,
} from "@/lib/api/repos";
import { errorMessage } from "@/lib/format";
import { useRepositories } from "@/lib/hooks/use-repositories";

const POLL_INTERVAL_MS = 700;
const MAX_POLLS = 900; // ~10 minutes; scanning a huge repo should still finish sooner.

export function RepositoriesView() {
  const { repositories, loading, error, refresh } = useRepositories();
  const [runs, setRuns] = useState<Record<number, ScanRun | null>>({});
  const [actionError, setActionError] = useState<string | null>(null);
  const polling = useRef<Set<number>>(new Set());

  const pollScan = useCallback(
    async (repoId: number) => {
      if (polling.current.has(repoId)) {
        return;
      }
      polling.current.add(repoId);
      try {
        for (let attempt = 0; attempt < MAX_POLLS; attempt += 1) {
          const run = await getScanStatus(repoId);
          setRuns((previous) => ({ ...previous, [repoId]: run }));

          if (run && (run.status === "completed" || run.status === "failed")) {
            await refresh();
            return;
          }
          await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
        }
      } catch (caught) {
        setActionError(errorMessage(caught));
      } finally {
        polling.current.delete(repoId);
      }
    },
    [refresh],
  );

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
        await startScan(repository.id);
        await refresh();
        void pollScan(repository.id);
      } catch (caught) {
        setActionError(errorMessage(caught));
      }
    },
    [pollScan, refresh],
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
              onScan={(target) => void handleScan(target)}
              onDelete={(target) => void handleDelete(target)}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}
