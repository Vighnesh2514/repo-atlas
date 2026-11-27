import { Badge } from "@/components/ui/badge";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import type { GitCommits } from "@/lib/api/git";
import { formatCount, formatDateTime } from "@/lib/format";

export function RecentCommits({
  commits,
  loading,
  error,
}: {
  commits: GitCommits | null;
  loading: boolean;
  error: string | null;
}) {
  return (
    <Panel className="overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-medium text-ink">Recent commits</h2>
          <p className="mt-0.5 text-[10px] text-ink-faint">
            Bounded local history. Changed-file lists are capped per commit.
          </p>
        </div>
        {commits ? <Badge tone="neutral">{formatCount(commits.returned)}</Badge> : null}
      </div>
      {loading ? (
        <div className="space-y-2 p-4">
          {Array.from({ length: 3 }).map((_, index) => (
            <div key={index} className="h-12 animate-pulse rounded bg-surface-raised" />
          ))}
        </div>
      ) : error ? (
        <p className="px-4 py-4 text-[11px] text-danger">{error}</p>
      ) : !commits || commits.commits.length === 0 ? (
        <div className="flex items-center gap-2 px-4 py-5 text-[11px] text-ink-faint">
          <Icon name="branch" className="size-4" />
          {commits?.empty_repo ? "This repository has no commits yet." : "No commits found."}
        </div>
      ) : (
        <ul className="divide-y divide-line">
          {commits.commits.map((commit) => (
            <li key={commit.hash} className="px-4 py-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-[10px] text-accent">{commit.short_hash}</span>
                <span className="min-w-0 flex-1 truncate text-[11px] text-ink">
                  {commit.subject}
                </span>
                <span className="text-[9px] text-ink-faint">
                  {formatDateTime(commit.committed_at)}
                </span>
              </div>
              <p className="mt-1 text-[9px] text-ink-faint">
                {commit.author} · {formatCount(commit.file_count)} file
                {commit.file_count === 1 ? "" : "s"}
                {commit.files_truncated ? " · file list truncated" : ""}
              </p>
              {commit.changed_files.length > 0 ? (
                <p className="mt-1 truncate font-mono text-[9px] text-ink-faint">
                  {commit.changed_files.slice(0, 4).join(", ")}
                  {commit.file_count > 4 ? " …" : ""}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
