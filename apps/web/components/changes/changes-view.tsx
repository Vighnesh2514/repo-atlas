"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

import { ChangesSidebar } from "@/components/changes/changes-sidebar";
import { ChangeImpactPanel } from "@/components/changes/change-impact-panel";
import { DiffViewer } from "@/components/changes/diff-viewer";
import { ReviewPanel } from "@/components/changes/review-panel";
import { GitStatusHeader } from "@/components/changes/git-status-header";
import { RecentCommits } from "@/components/changes/recent-commits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { RepositoryReadinessNotice } from "@/components/repositories/repository-readiness-notice";
import {
  fetchGitChanges,
  fetchGitCommits,
  fetchGitDiff,
  fetchGitStatus,
  friendlyGitError,
  type GitChange,
  type GitChangeScope,
  type GitCommits,
  type GitDiffScope,
  type GitFileDiff,
  type GitStatus,
} from "@/lib/api/git";
import { ApiError } from "@/lib/api/client";
import { errorMessage } from "@/lib/format";
import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";
import { cn } from "@/lib/utils/cn";

type LoadState<T> = { key: string; data?: T; error?: string };

function friendlyError(caught: unknown): string {
  return caught instanceof ApiError
    ? friendlyGitError(caught.code, caught.message)
    : errorMessage(caught);
}

function diffScopeFor(change: GitChange, scope: GitChangeScope): GitDiffScope {
  if (change.untracked) {
    return "untracked";
  }
  if (scope === "staged") {
    return "staged";
  }
  if (scope === "unstaged") {
    return "unstaged";
  }
  return "working";
}

export function ChangesView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const paramRepo = Number(searchParams.get("repo") ?? "");
  const initialRepo = Number.isInteger(paramRepo) && paramRepo > 0 ? paramRepo : null;
  const initialPath = searchParams.get("path");

  const {
    repositories,
    repository,
    selectRepository: selectRepositoryId,
    loading: reposLoading,
    error: reposError,
    refresh,
  } = useRepositorySelection(initialRepo);
  const repoId = repository?.id ?? null;

  const [scope, setScope] = useState<GitChangeScope>("all");
  const [selectedPath, setSelectedPath] = useState<string | null>(initialPath);
  const [refreshToken, setRefreshToken] = useState(0);

  const statusKey = `${repoId ?? "none"}:${refreshToken}`;
  const [statusLoad, setStatusLoad] = useState<LoadState<GitStatus> | null>(null);
  const statusRepoKey = repoId === null ? null : String(repoId);
  const status = statusLoad?.key.split(":")[0] === statusRepoKey ? statusLoad.data : null;
  const statusError = statusLoad?.key === statusKey ? statusLoad.error : undefined;
  const statusLoading = repoId !== null && statusLoad?.key !== statusKey;

  useEffect(() => {
    if (repoId === null) {
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const data = await fetchGitStatus(repoId);
        if (!cancelled) {
          setStatusLoad({ key: statusKey, data });
        }
      } catch (caught) {
        if (!cancelled) {
          setStatusLoad({ key: statusKey, error: friendlyError(caught) });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [repoId, statusKey]);

  const changesKey = `${repoId ?? "none"}:${scope}:${refreshToken}`;
  const [changesLoad, setChangesLoad] = useState<LoadState<{ changes: GitChange[]; total: number }> | null>(null);
  const changes = useMemo(
    () => (changesLoad?.key === changesKey ? changesLoad.data?.changes ?? [] : []),
    [changesLoad, changesKey],
  );
  const changesTotal = changesLoad?.key === changesKey ? changesLoad.data?.total ?? 0 : 0;
  const changesError = changesLoad?.key === changesKey ? changesLoad.error : undefined;
  const changesLoading = Boolean(repoId && status?.available) && changesLoad?.key !== changesKey;

  useEffect(() => {
    if (repoId === null || !status?.available) {
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const data = await fetchGitChanges(repoId, { scope, pageSize: 200 });
        if (!cancelled) {
          setChangesLoad({
            key: changesKey,
            data: { changes: data.changes, total: data.total },
          });
        }
      } catch (caught) {
        if (!cancelled) {
          setChangesLoad({ key: changesKey, error: friendlyError(caught) });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [repoId, scope, refreshToken, status?.available, changesKey]);

  const commitsKey = `${repoId ?? "none"}:${refreshToken}`;
  const [commitsLoad, setCommitsLoad] = useState<LoadState<GitCommits> | null>(null);
  const commits = commitsLoad?.key === commitsKey ? commitsLoad.data : null;
  const commitsError = commitsLoad?.key === commitsKey ? commitsLoad.error : undefined;
  const commitsLoading = Boolean(repoId && status?.available) && commitsLoad?.key !== commitsKey;

  useEffect(() => {
    if (repoId === null || !status?.available) {
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const data = await fetchGitCommits(repoId, { limit: 15 });
        if (!cancelled) {
          setCommitsLoad({ key: commitsKey, data });
        }
      } catch (caught) {
        if (!cancelled) {
          setCommitsLoad({ key: commitsKey, error: friendlyError(caught) });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [repoId, refreshToken, status?.available, commitsKey]);

  const effectivePath = useMemo(() => {
    if (selectedPath && changes.some((change) => change.path === selectedPath)) {
      return selectedPath;
    }
    return changes[0]?.path ?? null;
  }, [selectedPath, changes]);

  const selectedChange =
    changes.find((change) => change.path === effectivePath) ?? null;
  const diffScope: GitDiffScope | null = selectedChange
    ? diffScopeFor(selectedChange, scope)
    : null;

  const diffKey = `${repoId ?? "none"}:${effectivePath ?? "none"}:${diffScope ?? "none"}:${refreshToken}`;
  const [diffLoad, setDiffLoad] = useState<LoadState<GitFileDiff> | null>(null);
  const diff = diffLoad?.key === diffKey ? diffLoad.data : null;
  const diffError = diffLoad?.key === diffKey ? diffLoad.error : undefined;
  const diffLoading =
    Boolean(repoId && effectivePath && diffScope) && diffLoad?.key !== diffKey;
  const diffRequest = useRef(0);

  useEffect(() => {
    if (repoId === null || !effectivePath || !diffScope) {
      return;
    }
    const request = diffRequest.current + 1;
    diffRequest.current = request;
    let cancelled = false;
    void (async () => {
      try {
        const data = await fetchGitDiff(repoId, {
          path: effectivePath,
          scope: diffScope,
          context: 3,
        });
        if (!cancelled && diffRequest.current === request) {
          setDiffLoad({ key: diffKey, data });
        }
      } catch (caught) {
        if (!cancelled && diffRequest.current === request) {
          setDiffLoad({ key: diffKey, error: friendlyError(caught) });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [repoId, effectivePath, diffScope, diffKey]);

  const refreshAll = () => {
    setRefreshToken((value) => value + 1);
  };

  const changeRepository = (value: string) => {
    const nextId = Number(value);
    selectRepositoryId(nextId);
    router.replace(`/changes?repo=${nextId}`, { scroll: false });
    setSelectedPath(null);
    setScope("all");
  };

  if (reposLoading && repositories.length === 0) {
    return (
      <Panel className="p-6">
        <Skeleton className="h-9 w-56" />
        <Skeleton className="mt-4 h-[540px] w-full" />
      </Panel>
    );
  }

  if (reposError) {
    return (
      <Panel className="p-6">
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
          description="Import and index a repository before inspecting Git changes."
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
      <GitStatusHeader status={status ?? null} loading={statusLoading} onRefresh={refreshAll} />

      {statusError ? (
        <p role="alert" className="rounded-panel border border-danger/30 bg-danger/10 px-4 py-2.5 text-xs text-danger">
          {statusError}
        </p>
      ) : null}

      {statusLoading ? (
        <Panel className="p-6">
          <Skeleton className="h-8 w-48" />
          <Skeleton className="mt-4 h-[480px] w-full" />
        </Panel>
      ) : status && !status.available ? (
        <Panel>
          <EmptyState
            icon={<Icon name="branch" className="size-5" />}
            title="Git is not available for this repository"
            description={
              status.error_message ??
              "RepoAtlas can only inspect exact-root Git worktrees in this phase."
            }
          />
        </Panel>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
          <ChangesSidebar
            repositories={repositories}
            repositoryId={repository.id}
            onRepositoryChange={changeRepository}
            scope={scope}
            onScopeChange={(next) => {
              setScope(next);
              setSelectedPath(null);
            }}
            changes={changes}
            selectedPath={effectivePath}
            onSelect={(change) => {
              setSelectedPath(change.path);
            }}
            total={changesTotal}
            loading={changesLoading}
          />

          <Panel className="flex min-h-[520px] flex-col overflow-hidden">
            {changesError ? (
              <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
                <p role="alert" className="text-sm text-danger">{changesError}</p>
                <Button variant="secondary" size="sm" onClick={refreshAll}>
                  <Icon name="refresh" className="size-3.5" />
                  Try again
                </Button>
              </div>
            ) : !selectedChange ? (
              <EmptyState
                icon={<Icon name="branch" className="size-5" />}
                title="No changed file selected"
                description={
                  status?.empty_repo
                    ? "This repository has no commits yet. Untracked source files can still appear in the file list."
                    : "Select a changed file to inspect its diff."
                }
              />
            ) : (
              <>
                <div className="border-b border-line px-4 py-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge tone="neutral">{selectedChange.change_type.replaceAll("_", " ")}</Badge>
                    {selectedChange.staged ? <Badge tone="ok">staged</Badge> : null}
                    {selectedChange.unstaged ? <Badge tone="warn">unstaged</Badge> : null}
                    {selectedChange.untracked ? <Badge tone="neutral">untracked</Badge> : null}
                    {selectedChange.binary ? <Badge tone="neutral">binary</Badge> : null}
                    <span className="ml-auto font-mono text-[10px] text-ink-faint">
                      {diffScope}
                    </span>
                  </div>
                  <div className="mt-1.5 flex flex-wrap items-center gap-2">
                    <p className="min-w-0 flex-1 break-all font-mono text-[11px] text-ink">
                      {selectedChange.path}
                    </p>
                    {selectedChange.change_type !== "deleted" && !selectedChange.untracked ? (
                      <Link
                        href={`/explorer?repo=${repository.id}&path=${encodeURIComponent(selectedChange.path)}`}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-[10px] text-accent hover:text-accent-strong"
                      >
                        <Icon name="code" className="size-3" />
                        Open in Code Explorer
                      </Link>
                    ) : null}
                  </div>
                  {selectedChange.old_path ? (
                    <p className="mt-1 break-all font-mono text-[10px] text-ink-faint">
                      from {selectedChange.old_path}
                    </p>
                  ) : null}
                  {selectedChange.warnings.length > 0 ? (
                    <p className="mt-1 text-[10px] leading-4 text-warn">
                      {selectedChange.warnings.join(" ")}
                    </p>
                  ) : null}
                </div>

                {diffLoading ? (
                  <div className="space-y-2 p-4">
                    {Array.from({ length: 10 }).map((_, index) => (
                      <Skeleton
                        key={index}
                        className={cn("h-4", index % 3 === 0 ? "w-2/3" : "w-full")}
                      />
                    ))}
                  </div>
                ) : diffError ? (
                  <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center">
                    <p role="alert" className="text-sm text-danger">{diffError}</p>
                    {diffError.toLowerCase().includes("timed out") ? (
                      <p className="text-[11px] text-ink-faint">
                        Try refreshing or selecting a smaller file.
                      </p>
                    ) : null}
                  </div>
                ) : diff ? (
                  <DiffViewer diff={diff} />
                ) : (
                  <EmptyState
                    icon={<Icon name="file" className="size-5" />}
                    title="No diff available"
                    description="Select a changed file or refresh the Git status."
                  />
                )}
              </>
            )}
          </Panel>
        </div>
      )}

      {status?.available ? (
        <ChangeImpactPanel
          key={repoId ?? "none"}
          repoId={repoId}
          status={status}
          dataVersion={refreshToken}
        />
      ) : null}

      {status?.available ? (
        <ReviewPanel
          key={`review:${repoId ?? "none"}`}
          repoId={repoId}
          status={status}
          dataVersion={refreshToken}
        />
      ) : null}

      {status?.available ? (
        <RecentCommits
          commits={commits ?? null}
          loading={commitsLoading}
          error={commitsError ?? null}
        />
      ) : null}
    </div>
  );
}
