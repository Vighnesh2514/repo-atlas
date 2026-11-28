"use client";

import Link from "next/link";

import { RepositorySelector } from "@/components/repositories/repository-selector";
import { RepositoryStatusBadge } from "@/components/repositories/repository-status";
import { Badge } from "@/components/ui/badge";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { formatCount, formatRelativeTime } from "@/lib/format";
import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";

export function CurrentRepositoryPanel() {
  const { repositories, repository, selectRepository, loading } =
    useRepositorySelection();

  if (loading && repositories.length === 0) {
    return (
      <Panel className="p-4">
        <Skeleton className="h-4 w-40" />
        <Skeleton className="mt-3 h-8 w-64" />
      </Panel>
    );
  }

  if (!repository) {
    return null;
  }

  return (
    <Panel className="p-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-medium text-ink">Current repository</h2>
            <RepositoryStatusBadge status={repository.status} />
            <Badge tone="neutral">selection follows every workspace</Badge>
          </div>
          <p className="mt-0.5 text-[11px] text-ink-faint">
            Indexed {formatRelativeTime(repository.last_indexed_at)} ·{" "}
            {formatCount(repository.file_count)} files ·{" "}
            {formatCount(repository.symbol_count)} symbols
          </p>
        </div>
        <RepositorySelector
          repositories={repositories}
          value={repository.id}
          onChange={selectRepository}
          ariaLabel="Current repository"
        />
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3">
        {[
          ["Explore files", `/explorer?repo=${repository.id}`, "code"],
          ["Review changes", `/changes?repo=${repository.id}`, "branch"],
          ["Analyze impact", `/impact?repo=${repository.id}`, "graph"],
          ["Ask the assistant", `/assistant`, "sparkles"],
        ].map(([label, href, icon]) => (
          <Link
            key={href}
            href={href}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line px-2.5 text-[11px] text-ink-muted transition-colors hover:border-accent/40 hover:text-ink"
          >
            <Icon name={icon as "code" | "branch" | "graph" | "sparkles"} className="size-3.5" />
            {label}
          </Link>
        ))}
      </div>
    </Panel>
  );
}
