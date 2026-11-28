"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useState } from "react";

import { CodeViewer } from "@/components/code/code-viewer";
import { FileSearch } from "@/components/explorer/file-search";
import { FileTree } from "@/components/explorer/file-tree";
import { SymbolOutline } from "@/components/explorer/symbol-outline";
import { RepositorySelector } from "@/components/repositories/repository-selector";
import { RepositoryReadinessNotice } from "@/components/repositories/repository-readiness-notice";
import { RepositoryStatusBadge } from "@/components/repositories/repository-status";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { formatCount } from "@/lib/format";
import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";
import { cn } from "@/lib/utils/cn";

type ExplorerTab = "files" | "symbols";

function parseLine(value: string | null): number | null {
  if (!value) {
    return null;
  }
  const number = Number(value);
  return Number.isInteger(number) && number > 0 ? number : null;
}

export function ExplorerView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedId = Number(searchParams.get("repo") ?? "");
  const {
    repositories,
    repository,
    selectRepository,
    loading,
    error,
    refresh,
  } = useRepositorySelection(
    Number.isInteger(requestedId) && requestedId > 0 ? requestedId : null,
  );
  const [tab, setTab] = useState<ExplorerTab>("files");

  const filePath = searchParams.get("path") ?? "";
  const focusLine = parseLine(searchParams.get("line"));
  const focusEndLine = parseLine(searchParams.get("endLine"));

  const selectFile = useCallback(
    (path: string) => {
      if (!repository) {
        return;
      }
      const params = new URLSearchParams({ repo: String(repository.id), path });
      router.replace(`/explorer?${params.toString()}`, { scroll: false });
    },
    [repository, router],
  );

  const selectSymbol = useCallback(
    (symbol: { file_path: string; start_line: number; end_line: number }) => {
      if (!repository) {
        return;
      }
      const params = new URLSearchParams({
        repo: String(repository.id),
        path: symbol.file_path,
        line: String(symbol.start_line),
        endLine: String(symbol.end_line),
      });
      router.replace(`/explorer?${params.toString()}`, { scroll: false });
    },
    [repository, router],
  );

  const changeRepository = (value: string) => {
    const nextId = Number(value);
    selectRepository(nextId);
    const params = new URLSearchParams({ repo: value });
    router.replace(`/explorer?${params.toString()}`, { scroll: false });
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
          description="Import and scan a local repository before exploring its files."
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
          onChange={(repoId) => changeRepository(String(repoId))}
          ariaLabel="Repository"
        />
        <RepositoryStatusBadge status={repository.status} />
        <span className="text-[11px] text-ink-faint">
          {formatCount(repository.file_count)} files · {formatCount(repository.directory_count)}{" "}
          folders · {formatCount(repository.symbol_count)} symbols
        </span>
        {filePath ? (
          <Link
            href={`/impact?repo=${repository.id}&path=${encodeURIComponent(filePath)}`}
            className="ml-auto inline-flex items-center gap-1 text-[11px] text-ink-muted transition-colors hover:text-ink"
          >
            <Icon name="branch" className="size-3.5" />
            Analyze impact
          </Link>
        ) : null}
        <Link
          href="/repositories"
          className={cn(
            "text-[11px] text-ink-muted transition-colors hover:text-ink",
            filePath ? "" : "ml-auto",
          )}
        >
          Manage repositories
        </Link>
      </div>

      <div className="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
        <Panel className="flex h-[70vh] min-h-[420px] flex-col overflow-hidden">
          <div
            role="tablist"
            aria-label="Explorer panel"
            className="flex shrink-0 gap-1 border-b border-line p-2"
          >
            {(
              [
                ["files", "Files"],
                ["symbols", "Symbols"],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={tab === value}
                onClick={() => setTab(value)}
                className={cn(
                  "rounded-md px-2.5 py-1.5 text-[11px] font-medium transition-colors",
                  tab === value
                    ? "bg-surface-raised text-ink"
                    : "text-ink-faint hover:text-ink",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          {tab === "files" ? (
            <>
              <div className="border-b border-line p-2.5">
                <FileSearch repoId={repository.id} onSelect={selectFile} />
              </div>
              <div className="min-h-0 flex-1 overflow-auto p-2">
                <FileTree
                  key={repository.id}
                  repoId={repository.id}
                  activePath={filePath}
                  onSelect={selectFile}
                />
              </div>
              <div className="border-t border-line px-3 py-2 text-[10px] text-ink-faint">
                Structure only · contents are read on demand
              </div>
            </>
          ) : (
            <div className="min-h-0 flex-1">
              <SymbolOutline
                key={`${repository.id}:${filePath}`}
                repoId={repository.id}
                path={filePath}
                onSelect={selectSymbol}
              />
            </div>
          )}
        </Panel>

        <Panel className="h-[70vh] min-h-[420px] overflow-hidden">
          <CodeViewer
            key={`${repository.id}:${filePath}`}
            repoId={repository.id}
            path={filePath}
            focusLine={focusLine}
            focusEndLine={focusEndLine}
          />
        </Panel>
      </div>
    </div>
  );
}
