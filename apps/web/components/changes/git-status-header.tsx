import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import type { GitStatus } from "@/lib/api/git";
import { formatCount } from "@/lib/format";
import { cn } from "@/lib/utils/cn";

export function GitStatusHeader({
  status,
  loading,
  onRefresh,
}: {
  status: GitStatus | null;
  loading: boolean;
  onRefresh: () => void;
}) {
  return (
    <Panel className="p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Icon name="branch" className={cn("size-4", status?.available ? "text-accent" : "text-ink-faint")} />
        <span className="text-[12px] font-medium text-ink">
          {status?.branch ?? (status?.detached ? "detached HEAD" : "Git")}
        </span>
        {status?.head_short ? (
          <span data-testid="git-head-short" className="font-mono text-[10px] text-ink-faint">
            {status.head_short}
          </span>
        ) : null}
        {status?.detached ? <Badge tone="warn">detached</Badge> : null}
        {status?.empty_repo ? <Badge tone="neutral">no commits</Badge> : null}
        {status?.dirty ? <Badge tone="warn">working tree changed</Badge> : null}
        {status?.available && !status.dirty ? <Badge tone="ok">clean</Badge> : null}
        {status && !status.available ? <Badge tone="danger">Git unavailable</Badge> : null}

        <div className="ml-auto flex items-center gap-3 text-[10px] text-ink-faint">
          {status?.available ? (
            <>
              <span className="text-ok">{formatCount(status.staged_count)} staged</span>
              <span className="text-warn">{formatCount(status.unstaged_count)} unstaged</span>
              <span>{formatCount(status.untracked_count)} untracked</span>
              {status.conflicted_count > 0 ? (
                <span className="text-danger">{formatCount(status.conflicted_count)} conflicts</span>
              ) : null}
            </>
          ) : null}
          <Button variant="secondary" size="sm" onClick={onRefresh} disabled={loading}>
            <Icon name="refresh" className={cn("size-3.5", loading && "animate-spin")} />
            {loading ? "Refreshing…" : "Refresh"}
          </Button>
        </div>
      </div>
      {status && !status.available ? (
        <p className="mt-2 rounded-lg border border-warn/25 bg-warn/10 px-3 py-2 text-[11px] leading-5 text-warn">
          {status.error_message ?? "Git inspection is unavailable for this repository."}
        </p>
      ) : null}
      {status?.limitations.length ? (
        <p className="mt-2 text-[10px] leading-4 text-ink-faint">
          {status.limitations.slice(0, 2).join(" ")}
        </p>
      ) : null}
    </Panel>
  );
}
