"use client";

import Link from "next/link";
import { useState } from "react";

import { RepositoryStatusBadge } from "@/components/repositories/repository-status";
import { ScanProgressPanel } from "@/components/repositories/scan-progress";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import type { RepositorySummary, ScanProgress, ScanRun } from "@/lib/api/repos";
import { formatBytes, formatCount, formatRelativeTime } from "@/lib/format";

interface RepositoryCardProps {
  repository: RepositorySummary;
  run: ScanRun | null | undefined;
  progress?: ScanProgress | null;
  canCancel?: boolean;
  cancelling?: boolean;
  onScan: (repository: RepositorySummary) => void;
  onCancel?: (repository: RepositorySummary) => void;
  onDelete: (repository: RepositorySummary) => void;
}

export function RepositoryCard({
  repository,
  run,
  progress = null,
  canCancel = false,
  cancelling = false,
  onScan,
  onCancel,
  onDelete,
}: RepositoryCardProps) {
  const [confirming, setConfirming] = useState(false);
  const scanning =
    repository.status === "indexing" ||
    run?.status === "queued" ||
    run?.status === "running";

  return (
    <Panel className="flex flex-col overflow-hidden">
      <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
        <div className="flex min-w-0 items-start gap-2.5">
          <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg border border-line bg-surface-raised text-ink-muted">
            <Icon name="repositories" className="size-4" />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="truncate text-sm font-medium text-ink">{repository.name}</h2>
              {repository.is_git ? (
                <span className="rounded border border-line px-1.5 py-0.5 font-mono text-[10px] text-ink-faint">
                  git
                </span>
              ) : null}
            </div>
            <p
              className="mt-0.5 truncate font-mono text-[11px] text-ink-faint"
              title={repository.root_path}
            >
              {repository.root_path}
            </p>
          </div>
        </div>
        <RepositoryStatusBadge status={repository.status} />
      </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 px-5 py-4 text-xs sm:grid-cols-4">
        <div>
          <dt className="text-[10px] uppercase tracking-[0.12em] text-ink-faint">Files</dt>
          <dd className="mt-1 font-mono text-ink">{formatCount(repository.file_count)}</dd>
        </div>
        <div>
          <dt className="text-[10px] uppercase tracking-[0.12em] text-ink-faint">Folders</dt>
          <dd className="mt-1 font-mono text-ink">{formatCount(repository.directory_count)}</dd>
        </div>
        <div>
          <dt className="text-[10px] uppercase tracking-[0.12em] text-ink-faint">Symbols</dt>
          <dd className="mt-1 font-mono text-ink">{formatCount(repository.symbol_count)}</dd>
        </div>
        <div>
          <dt className="text-[10px] uppercase tracking-[0.12em] text-ink-faint">Size</dt>
          <dd className="mt-1 font-mono text-ink">{formatBytes(repository.total_size_bytes)}</dd>
        </div>
      </dl>

      <div className="mt-auto border-t border-line px-5 py-3">
        {scanning ? (
          progress ? (
            <ScanProgressPanel progress={progress} />
          ) : (
            <div className="mb-3 flex items-center gap-2 text-[11px] text-accent">
              <span aria-hidden="true" className="size-1.5 animate-pulse rounded-full bg-accent" />
              <span>
                {run && run.files_parsed > 0
                  ? `Parsing ${formatCount(run.files_parsed)} files · ${formatCount(run.symbols_extracted)} symbols`
                  : "Scanning…"}
                {run && run.files_parsed === 0
                  ? ` ${formatCount(run.files_indexed)} files, ${formatCount(run.directories_seen)} folders`
                  : ""}
              </span>
            </div>
          )
        ) : null}

        {run?.status === "failed" ? (
          <p role="alert" className="mb-3 text-[11px] text-danger">
            {run.error_message ?? "The last scan failed."}
          </p>
        ) : null}

        {run?.status === "cancelled" ? (
          <p className="mb-3 text-[11px] text-warn">
            Scan cancelled. The previously published index is still available.
          </p>
        ) : null}

        {run?.truncated ? (
          <p className="mb-3 text-[11px] text-warn">
            Scan stopped at the configured file limit. Some files are not indexed.
          </p>
        ) : null}

        <div className="flex flex-wrap items-center gap-2">
          <Link
            href={`/explorer?repo=${repository.id}`}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-accent px-3 text-xs font-medium text-canvas transition-colors hover:bg-accent-strong"
          >
            Open
            <Icon name="arrow-right" className="size-3.5" />
          </Link>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => onScan(repository)}
            disabled={scanning}
          >
            <Icon name="refresh" className="size-3.5" />
            {repository.status === "new" ? "Scan" : "Rescan"}
          </Button>
          {scanning && canCancel && onCancel ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onCancel(repository)}
              disabled={cancelling}
            >
              <Icon name="close" className="size-3.5" />
              {cancelling ? "Cancelling…" : "Cancel scan"}
            </Button>
          ) : null}

          <div className="ml-auto flex items-center gap-2">
            {confirming ? (
              <>
                <span className="text-[11px] text-ink-muted">Remove from RepoAtlas?</span>
                <Button variant="ghost" size="sm" onClick={() => setConfirming(false)}>
                  Cancel
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  className="border-danger/40 text-danger hover:bg-danger/10"
                  onClick={() => onDelete(repository)}
                >
                  <Icon name="trash" className="size-3.5" />
                  Confirm
                </Button>
              </>
            ) : (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setConfirming(true)}
                aria-label={`Remove ${repository.name} from RepoAtlas`}
              >
                <Icon name="trash" className="size-3.5" />
                Remove
              </Button>
            )}
          </div>
        </div>

        <p className="mt-2 text-[11px] text-ink-faint">
          Last scan: {formatRelativeTime(repository.last_indexed_at)} ·{" "}
          {formatCount(repository.symbol_count)} symbols · {formatCount(repository.import_count)}{" "}
          imports
        </p>
      </div>
    </Panel>
  );
}
