"use client";

import Link from "next/link";

import { RepositoryStatusBadge } from "@/components/repositories/repository-status";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { formatCount, formatRelativeTime } from "@/lib/format";
import { useRepositories } from "@/lib/hooks/use-repositories";

export function RecentRepositories() {
  const { repositories, loading, error, refresh } = useRepositories();
  const recent = repositories.slice(0, 3);

  return (
    <Panel className="overflow-hidden">
      <div className="flex items-center justify-between gap-4 border-b border-line px-5 py-4">
        <div>
          <h2 className="text-sm font-medium text-ink">Recent repositories</h2>
          <p className="mt-0.5 text-[11px] text-ink-faint">Repositories you have opened locally</p>
        </div>
        <Link
          href="/repositories"
          className="inline-flex items-center gap-1.5 text-[11px] text-ink-muted transition-colors hover:text-ink"
        >
          View all
          <Icon name="arrow-right" className="size-3.5" />
        </Link>
      </div>

      {loading ? (
        <div className="space-y-3 p-5">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-2/3" />
        </div>
      ) : null}

      {!loading && error ? (
        <div className="p-5">
          <p role="alert" className="text-xs text-danger">
            {error}
          </p>
          <Button variant="secondary" size="sm" className="mt-3" onClick={() => void refresh()}>
            <Icon name="refresh" className="size-3.5" />
            Try again
          </Button>
        </div>
      ) : null}

      {!loading && !error && recent.length === 0 ? (
        <EmptyState
          icon={<Icon name="repositories" className="size-5" />}
          title="No repositories yet"
          description="Imported repositories appear here with their index status and last scan time."
        />
      ) : null}

      {!loading && !error && recent.length > 0 ? (
        <ul className="divide-y divide-line">
          {recent.map((repository) => (
            <li key={repository.id}>
              <Link
                href={`/explorer?repo=${repository.id}`}
                className="flex items-center gap-3 px-5 py-3 transition-colors hover:bg-surface-raised/60"
              >
                <span className="flex size-8 shrink-0 items-center justify-center rounded-lg border border-line bg-surface-raised text-ink-muted">
                  <Icon name="repositories" className="size-4" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-medium text-ink">
                    {repository.name}
                  </span>
                  <span className="block truncate text-[11px] text-ink-faint">
                    {formatCount(repository.file_count)} files ·{" "}
                    {formatRelativeTime(repository.last_indexed_at)}
                  </span>
                </span>
                <RepositoryStatusBadge status={repository.status} />
                <Icon name="chevron-right" className="size-3.5 shrink-0 text-ink-faint" />
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
    </Panel>
  );
}
