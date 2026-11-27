import { Badge } from "@/components/ui/badge";
import { Icon } from "@/components/ui/icons";
import type { GitChange } from "@/lib/api/git";
import { formatCount } from "@/lib/format";
import { cn } from "@/lib/utils/cn";

const CHANGE_TONE: Record<string, "ok" | "warn" | "danger" | "neutral" | "accent"> = {
  added: "ok",
  modified: "warn",
  deleted: "danger",
  renamed: "accent",
  copied: "accent",
  untracked: "neutral",
  unmerged: "danger",
  type_changed: "warn",
};

function changeLabel(change: GitChange): string {
  if (change.change_type === "renamed" && change.old_path) {
    return "renamed";
  }
  return change.change_type.replaceAll("_", " ");
}

export function ChangesFileList({
  changes,
  selectedPath,
  onSelect,
  total,
}: {
  changes: GitChange[];
  selectedPath: string | null;
  onSelect: (change: GitChange) => void;
  total: number;
}) {
  if (changes.length === 0) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center">
        <span className="flex size-9 items-center justify-center rounded-lg border border-line bg-surface-raised text-ok">
          <Icon name="check" className="size-4" />
        </span>
        <p className="text-[12px] text-ink">No changes in this scope.</p>
        <p className="max-w-[240px] text-[10px] leading-4 text-ink-faint">
          The working tree or selected Git scope is clean.
        </p>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center justify-between border-b border-line px-3 py-2 text-[10px] text-ink-faint">
        <span>{formatCount(total)} changed file{total === 1 ? "" : "s"}</span>
        <span>{formatCount(changes.length)} shown</span>
      </div>
      <ul className="min-h-0 flex-1 overflow-y-auto p-1.5">
        {changes.map((change) => (
          <li key={`${change.path}:${change.old_path ?? ""}`}>
            <button
              type="button"
              onClick={() => onSelect(change)}
              className={cn(
                "w-full rounded-lg px-2.5 py-2 text-left transition-colors",
                selectedPath === change.path
                  ? "bg-surface-raised"
                  : "hover:bg-surface-raised/70",
              )}
            >
              <div className="flex items-center gap-1.5">
                <Badge tone={CHANGE_TONE[change.change_type] ?? "neutral"}>
                  {changeLabel(change)}
                </Badge>
                {change.untracked ? <Badge tone="neutral">untracked</Badge> : null}
                {change.binary ? <Badge tone="neutral">binary</Badge> : null}
                {change.staged ? (
                  <span className="ml-auto font-mono text-[9px] text-ok">staged</span>
                ) : null}
                {change.unstaged ? (
                  <span
                    className={cn(
                      "font-mono text-[9px] text-warn",
                      change.staged ? "" : "ml-auto",
                    )}
                  >
                    unstaged
                  </span>
                ) : null}
              </div>
              <p className="mt-1 break-all font-mono text-[10px] leading-4 text-ink">
                {change.path}
              </p>
              {change.old_path ? (
                <p className="mt-0.5 break-all font-mono text-[9px] text-ink-faint">
                  from {change.old_path}
                </p>
              ) : null}
              <div className="mt-1 flex items-center gap-2 text-[9px] text-ink-faint">
                {change.additions !== null ? <span className="text-ok">+{change.additions}</span> : null}
                {change.deletions !== null ? (
                  <span className="text-danger">−{change.deletions}</span>
                ) : null}
                <span className="ml-auto">{change.index_state.replaceAll("_", " ")}</span>
              </div>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
