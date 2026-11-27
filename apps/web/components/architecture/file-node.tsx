"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";

import type { GraphNode } from "@/lib/api/graph";
import { cn } from "@/lib/utils/cn";

export type FileNodeData = {
  node: GraphNode;
  showUnresolved: boolean;
  impact?: {
    depth: number;
    direct: boolean;
    isTest: boolean;
    score: number;
    inCycle: boolean;
  };
} & Record<string, unknown>;

export type FileFlowNode = Node<FileNodeData, "file">;

const LANGUAGE_STYLES: Record<string, { dot: string; label: string }> = {
  python: { dot: "bg-emerald-400", label: "Python" },
  typescript: { dot: "bg-sky-400", label: "TypeScript" },
  javascript: { dot: "bg-amber-300", label: "JavaScript" },
  tsx: { dot: "bg-sky-300", label: "TSX" },
  unknown: { dot: "bg-slate-500", label: "Text" },
};

export function FileNode({ data, selected }: NodeProps<FileFlowNode>) {
  const node = data.node;
  const style = LANGUAGE_STYLES[node.language ?? "unknown"] ?? LANGUAGE_STYLES.unknown;
  const unresolved = node.external_imports + node.unresolved_imports + node.ambiguous_imports;
  const parseFailed = node.parse_status === "failed";
  const parsePartial = node.parse_status === "partial";

  return (
    <div
      className={cn(
        "w-full rounded-lg border bg-surface px-3 py-2.5 text-left shadow-sm transition-colors",
        selected ? "border-accent/70 ring-1 ring-accent/30" : "border-line hover:border-line-strong",
      )}
    >
      <Handle
        type="target"
        position={Position.Top}
        className="!size-1.5 !border-0 !bg-ink-faint"
      />

      <div className="flex items-center gap-1.5">
        <span aria-hidden="true" className={cn("size-1.5 shrink-0 rounded-full", style.dot)} />
        <span className="min-w-0 flex-1 truncate text-[11px] font-medium text-ink" title={node.path}>
          {node.name}
        </span>
        {node.is_isolated ? (
          <span className="shrink-0 rounded border border-line px-1 py-0.5 text-[8px] uppercase tracking-wide text-ink-faint">
            isolated
          </span>
        ) : null}
      </div>

      <p className="mt-0.5 truncate font-mono text-[9px] text-ink-faint" title={node.path}>
        {node.dir_path || "/"}
      </p>

      <div className="mt-1.5 flex items-center justify-between gap-2 text-[9px] text-ink-muted">
        <span>{node.symbol_count} symbols</span>
        <span className="font-mono">
          {node.in_degree} in · {node.out_degree} out
        </span>
      </div>

      {data.impact ? (
        <div className="mt-1.5 flex flex-wrap items-center gap-1 text-[8px]">
          <span
            className={cn(
              "rounded border px-1 py-0.5 uppercase tracking-wide",
              data.impact.depth === 0
                ? "border-accent/30 bg-accent/10 text-accent-strong"
                : data.impact.direct
                  ? "border-ok/25 bg-ok/10 text-ok"
                  : "border-line bg-surface-raised text-ink-faint",
            )}
          >
            {data.impact.depth === 0
              ? "selected"
              : data.impact.direct
                ? "direct"
                : `depth ${data.impact.depth}`}
          </span>
          <span className="rounded border border-line px-1 py-0.5 font-mono text-ink-muted">
            score {data.impact.score}
          </span>
          {data.impact.isTest ? (
            <span className="rounded border border-warn/25 bg-warn/10 px-1 py-0.5 text-warn">
              test
            </span>
          ) : null}
          {data.impact.inCycle ? (
            <span className="rounded border border-danger/25 bg-danger/10 px-1 py-0.5 text-danger">
              cycle
            </span>
          ) : null}
        </div>
      ) : null}

      <div className="mt-1 flex items-center gap-1.5">
        <span className="rounded border border-line px-1 py-0.5 text-[8px] uppercase tracking-wide text-ink-faint">
          {style.label}
        </span>
        {parseFailed ? (
          <span className="text-[8px] uppercase tracking-wide text-danger">parse failed</span>
        ) : null}
        {parsePartial ? (
          <span className="text-[8px] uppercase tracking-wide text-warn">partial</span>
        ) : null}
        {data.showUnresolved && unresolved > 0 ? (
          <span
            className="ml-auto rounded border border-warn/25 bg-warn/10 px-1 py-0.5 text-[8px] text-warn"
            title={`${node.external_imports} external, ${node.unresolved_imports} unresolved, ${node.ambiguous_imports} ambiguous`}
          >
            {unresolved} unresolved
          </span>
        ) : null}
      </div>

      <Handle
        type="source"
        position={Position.Bottom}
        className="!size-1.5 !border-0 !bg-ink-faint"
      />
    </div>
  );
}
