"use client";

import type { RepositorySummary } from "@/lib/api/repos";

export function RepositorySelector({
  repositories,
  value,
  onChange,
  ariaLabel = "Repository",
  disabled = false,
}: {
  repositories: RepositorySummary[];
  value: number;
  onChange: (repoId: number) => void;
  ariaLabel?: string;
  disabled?: boolean;
}) {
  return (
    <label className="flex items-center gap-1.5 text-[11px] text-ink-faint">
      <span className="sr-only">{ariaLabel}</span>
      <select
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
        aria-label={ariaLabel}
        disabled={disabled || repositories.length === 0}
        className="h-8 max-w-[240px] rounded-lg border border-line bg-surface px-2 text-[11px] text-ink focus:border-accent/60 focus:outline-none disabled:opacity-60"
      >
        {repositories.map((repository) => (
          <option key={repository.id} value={repository.id}>
            {repository.name}
          </option>
        ))}
      </select>
    </label>
  );
}
