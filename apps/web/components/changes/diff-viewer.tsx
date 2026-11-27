import { Badge } from "@/components/ui/badge";
import { Icon } from "@/components/ui/icons";
import type { GitFileDiff, GitDiffHunk } from "@/lib/api/git";
import { cn } from "@/lib/utils/cn";

function Hunk({ hunk }: { hunk: GitDiffHunk }) {
  return (
    <div className="border-b border-line last:border-b-0">
      <div className="bg-surface-raised/70 px-3 py-1 font-mono text-[10px] text-ink-faint">
        @@ -{hunk.old_start},{hunk.old_lines} +{hunk.new_start},{hunk.new_lines} @@
      </div>
      <div className="min-w-max">
        {hunk.lines.map((line, index) => (
          <div
            key={`${index}-${line.old_line ?? "n"}-${line.new_line ?? "n"}`}
            className={cn(
              "flex min-h-5 items-start font-mono text-[11px] leading-5",
              line.kind === "added" && "bg-ok/10",
              line.kind === "removed" && "bg-danger/10",
            )}
          >
            <span className="w-12 shrink-0 border-r border-line/60 px-1 text-right text-[10px] text-ink-faint">
              {line.old_line ?? ""}
            </span>
            <span className="w-12 shrink-0 border-r border-line/60 px-1 text-right text-[10px] text-ink-faint">
              {line.new_line ?? ""}
            </span>
            <span
              className={cn(
                "w-4 shrink-0 select-none text-center",
                line.kind === "added"
                  ? "text-ok"
                  : line.kind === "removed"
                    ? "text-danger"
                    : "text-ink-faint",
              )}
            >
              {line.kind === "added" ? "+" : line.kind === "removed" ? "-" : " "}
            </span>
            <span className="whitespace-pre pr-4 text-ink-muted">{line.content || " "}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function DiffViewer({ diff }: { diff: GitFileDiff }) {
  if (diff.binary) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center">
        <span className="flex size-10 items-center justify-center rounded-lg border border-line bg-surface-raised text-ink-faint">
          <Icon name="file" className="size-4" />
        </span>
        <p className="text-sm text-ink">Binary file</p>
        <p className="max-w-sm text-[11px] text-ink-faint">
          Git reports this file as binary, so RepoAtlas does not attempt to decode or render
          its contents.
        </p>
      </div>
    );
  }

  if (diff.hunks.length === 0) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center">
        <span className="flex size-10 items-center justify-center rounded-lg border border-line bg-surface-raised text-ink-faint">
          <Icon name="check" className="size-4" />
        </span>
        <p className="text-sm text-ink">No textual diff in this scope.</p>
        <p className="max-w-sm text-[11px] text-ink-faint">
          The file may only have metadata changes, or the selected scope has no textual hunks.
        </p>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
        <Badge tone={diff.additions > 0 ? "ok" : "neutral"}>+{diff.additions}</Badge>
        <Badge tone={diff.deletions > 0 ? "danger" : "neutral"}>−{diff.deletions}</Badge>
        {diff.truncated ? (
          <Badge tone="warn">
            <Icon name="alert" className="size-3" />
            Diff truncated
          </Badge>
        ) : null}
        {diff.old_path ? (
          <span className="font-mono text-[10px] text-ink-faint">
            {diff.old_path} → {diff.path}
          </span>
        ) : null}
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {diff.hunks.map((hunk, index) => (
          <Hunk key={`${hunk.old_start}-${hunk.new_start}-${index}`} hunk={hunk} />
        ))}
      </div>
      {diff.truncated ? (
        <p className="border-t border-line bg-warn/10 px-3 py-2 text-[10px] text-warn">
          The diff exceeded the configured server limit. Only the returned portion is shown.
        </p>
      ) : null}
    </div>
  );
}
