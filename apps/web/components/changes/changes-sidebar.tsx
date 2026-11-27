"use client";

import { ChangesFileList } from "@/components/changes/changes-file-list";
import { Panel } from "@/components/ui/panel";
import type { RepositorySummary } from "@/lib/api/repos";
import type { GitChange, GitChangeScope } from "@/lib/api/git";
import { cn } from "@/lib/utils/cn";

const SCOPES: Array<{ value: GitChangeScope; label: string }> = [
  { value: "all", label: "All" },
  { value: "staged", label: "Staged" },
  { value: "unstaged", label: "Unstaged" },
  { value: "untracked", label: "Untracked" },
];

export function ChangesSidebar({
  repositories,
  repositoryId,
  onRepositoryChange,
  scope,
  onScopeChange,
  changes,
  selectedPath,
  onSelect,
  total,
  loading,
}: {
  repositories: RepositorySummary[];
  repositoryId: number;
  onRepositoryChange: (value: string) => void;
  scope: GitChangeScope;
  onScopeChange: (value: GitChangeScope) => void;
  changes: GitChange[];
  selectedPath: string | null;
  onSelect: (change: GitChange) => void;
  total: number;
  loading: boolean;
}) {
  return (
    <Panel className="flex min-h-[520px] flex-col overflow-hidden">
      <div className="border-b border-line p-3">
        <label className="flex items-center gap-1.5 text-[10px] text-ink-faint">
          <span className="sr-only">Repository</span>
          <select
            value={repositoryId}
            onChange={(event) => onRepositoryChange(event.target.value)}
            aria-label="Git repository"
            className="h-8 w-full rounded-lg border border-line bg-surface px-2 text-[11px] text-ink focus:border-accent/60 focus:outline-none"
          >
            {repositories.map((repository) => (
              <option key={repository.id} value={repository.id}>
                {repository.name}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div role="tablist" aria-label="Git change scope" className="flex gap-1 border-b border-line p-2">
        {SCOPES.map((item) => (
          <button
            key={item.value}
            type="button"
            role="tab"
            aria-selected={scope === item.value}
            onClick={() => onScopeChange(item.value)}
            className={cn(
              "rounded-md px-2 py-1.5 text-[10px] font-medium transition-colors",
              scope === item.value
                ? "bg-surface-raised text-ink"
                : "text-ink-faint hover:text-ink",
            )}
          >
            {item.label}
          </button>
        ))}
      </div>

      <div className="min-h-0 flex-1">
        {loading ? (
          <div className="space-y-2 p-3">
            {Array.from({ length: 6 }).map((_, index) => (
              <div key={index} className="h-16 animate-pulse rounded-lg bg-surface-raised" />
            ))}
          </div>
        ) : (
          <ChangesFileList
            changes={changes}
            selectedPath={selectedPath}
            onSelect={onSelect}
            total={total}
          />
        )}
      </div>
    </Panel>
  );
}
