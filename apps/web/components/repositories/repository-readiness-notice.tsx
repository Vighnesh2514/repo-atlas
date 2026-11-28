"use client";

import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Icon } from "@/components/ui/icons";
import type { RepositorySummary } from "@/lib/api/repos";

export function RepositoryReadinessNotice({
  repository,
  compact = false,
}: {
  repository: RepositorySummary;
  compact?: boolean;
}) {
  if (repository.status === "ready" && repository.file_count > 0) {
    return null;
  }

  const message =
    repository.status === "new"
      ? "This repository has not been indexed yet. Run Scan from Repositories to populate files, symbols and dependencies."
      : repository.status === "indexing"
        ? "Indexing is running. Files and analysis may be incomplete until this scan finishes."
        : repository.status === "error"
          ? "The last indexing run failed. Open Repositories to retry or inspect the error."
          : "No supported source files were indexed. The repository may be empty or contain only unsupported file types.";

  return (
    <div
      role="status"
      className={
        compact
          ? "flex flex-wrap items-center gap-2 rounded-lg border border-warn/25 bg-warn/10 px-3 py-2 text-[11px] text-warn"
          : "flex flex-wrap items-center gap-2 rounded-panel border border-warn/25 bg-warn/10 px-4 py-3 text-xs text-warn"
      }
    >
      <Icon name="alert" className="size-3.5 shrink-0" />
      <span className="min-w-0 flex-1">{message}</span>
      <Badge tone="warn">{repository.status}</Badge>
      <Link
        href="/repositories"
        className="inline-flex items-center gap-1 text-[10px] text-accent hover:text-accent-strong"
      >
        Open Repositories
        <Icon name="arrow-right" className="size-3" />
      </Link>
    </div>
  );
}
