"use client";

import type { ScanProgress } from "@/lib/api/repos";
import { formatCount, formatDuration } from "@/lib/format";

interface ScanProgressPanelProps {
  progress: ScanProgress;
}

interface ProgressDetail {
  /** ``null`` means the stage has no honest denominator; show indeterminate. */
  percent: number | null;
  done: number | null;
  total: number | null;
  summary: string;
}

/**
 * Turn live telemetry into a progress presentation.
 *
 * Percentages are only produced from counters with a real denominator
 * (files discovered before hashing, staged files before parsing). Every other
 * phase stays indeterminate on purpose: the total work is not known, so a
 * percentage would be fabricated.
 */
export function progressDetail(progress: ScanProgress): ProgressDetail {
  const discovered = progress.files_discovered;
  const hashed = progress.files_hashed;
  const staged = progress.files_staged;
  const parsed = progress.files_parsed ?? 0;
  const failed = progress.files_parse_failed ?? 0;
  const symbols = progress.symbols_extracted;
  const imports = progress.imports_extracted;

  switch (progress.phase) {
    case "hashing": {
      if (discovered && discovered > 0 && hashed !== null) {
        const done = Math.min(hashed, discovered);
        return {
          percent: Math.round((done / discovered) * 100),
          done,
          total: discovered,
          summary: `${formatCount(done)} of ${formatCount(discovered)} files checked`,
        };
      }
      return { percent: null, done: null, total: null, summary: "Checking file changes" };
    }
    case "parsing": {
      const done = parsed + failed;
      if (staged && staged > 0) {
        const clamped = Math.min(done, staged);
        return {
          percent: Math.round((clamped / staged) * 100),
          done: clamped,
          total: staged,
          summary:
            `${formatCount(clamped)} of ${formatCount(staged)} files analyzed` +
            (symbols !== null ? ` · ${formatCount(symbols)} symbols` : "") +
            (imports !== null ? ` · ${formatCount(imports)} imports` : ""),
        };
      }
      return {
        percent: null,
        done: null,
        total: null,
        summary:
          `${formatCount(done)} files analyzed` +
          (symbols !== null ? ` · ${formatCount(symbols)} symbols` : ""),
      };
    }
    case "discovering":
      return {
        percent: null,
        done: null,
        total: null,
        summary:
          discovered && discovered > 0
            ? `${formatCount(discovered)} files found so far`
            : "Reading the folder structure",
      };
    case "classifying":
      return {
        percent: null,
        done: null,
        total: null,
        summary:
          discovered && discovered > 0
            ? `Comparing ${formatCount(discovered)} files with the existing index`
            : "Comparing changes with the existing index",
      };
    case "staging":
      return {
        percent: null,
        done: null,
        total: null,
        summary:
          staged && staged > 0
            ? `${formatCount(staged)} changed files prepared`
            : "Preparing changed files",
      };
    case "resolving_imports":
      return {
        percent: null,
        done: null,
        total: null,
        summary:
          parsed > 0
            ? `Resolving imports for ${formatCount(parsed)} analyzed files`
            : "Resolving imports",
      };
    case "publishing":
      return {
        percent: null,
        done: null,
        total: null,
        summary: "Publishing atomically — your previous index stays available until this finishes",
      };
    case "queued":
      return { percent: null, done: null, total: null, summary: "Waiting to start" };
    default:
      return { percent: null, done: null, total: null, summary: progress.phase_label };
  }
}

export function ScanProgressPanel({ progress }: ScanProgressPanelProps) {
  const detail = progressDetail(progress);
  const cancelled = progress.cancellation_requested;

  return (
    <div className="mb-3 space-y-2">
      <div className="flex items-center justify-between gap-3 text-[11px]">
        <span className="flex min-w-0 items-center gap-2 text-accent" aria-live="polite">
          <span aria-hidden="true" className="size-1.5 shrink-0 animate-pulse rounded-full bg-accent" />
          <span className="truncate">{progress.phase_label}</span>
        </span>
        <span className="shrink-0 font-mono text-ink-faint">
          {formatDuration(progress.elapsed_seconds)}
        </span>
      </div>

      <div
        role="progressbar"
        aria-label={progress.phase_label}
        aria-valuemin={detail.percent === null ? undefined : 0}
        aria-valuemax={detail.total ?? undefined}
        aria-valuenow={detail.done ?? undefined}
        aria-valuetext={detail.summary}
        className="h-1.5 overflow-hidden rounded-full bg-line"
      >
        <div
          className={
            detail.percent === null
              ? "h-full w-1/3 animate-pulse rounded-full bg-accent"
              : "h-full rounded-full bg-accent transition-[width] duration-300"
          }
          style={detail.percent === null ? undefined : { width: `${detail.percent}%` }}
        />
      </div>

      <p className="text-[11px] text-ink-faint" aria-live="polite">
        {detail.summary}
      </p>

      {cancelled ? (
        <p className="text-[11px] text-warn" role="status">
          Cancellation requested — stopping after the current step. Your published index stays
          available.
        </p>
      ) : null}
    </div>
  );
}
