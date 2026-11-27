import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import { Skeleton } from "@/components/ui/skeleton";
import type { GraphEdge, GraphNode, GraphNodeDetails } from "@/lib/api/graph";
import { formatBytes, formatCount } from "@/lib/format";
import { cn } from "@/lib/utils/cn";

interface GraphDetailsPanelProps {
  repoId: number;
  selectedNodeId: number | null;
  details: { id: number; data?: GraphNodeDetails; error?: string } | null;
  selectedEdge: GraphEdge | null;
  expanding: boolean;
  onSelectNode: (node: GraphNode) => void;
  onExpand: (nodeId: number) => void;
}

function DeclarationList({ edge }: { edge: GraphEdge }) {
  return (
    <ul className="space-y-2">
      {edge.imports.map((item, index) => (
        <li
          key={`${item.module}-${item.imported_name ?? ""}-${item.line}-${index}`}
          className="rounded-md border border-line bg-canvas/40 px-2.5 py-2"
        >
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-mono text-[10px] text-ink">{item.module}</span>
            {item.imported_name ? (
              <span className="text-[10px] text-ink-muted">→ {item.imported_name}</span>
            ) : null}
            {item.alias ? <span className="text-[10px] text-ink-faint">as {item.alias}</span> : null}
            {item.is_type_only ? (
              <span className="rounded border border-line px-1 text-[9px] uppercase text-ink-faint">
                type
              </span>
            ) : null}
          </div>
          <p className="mt-1 text-[10px] text-ink-faint">
            line {item.line} · {item.import_type ?? item.kind} · {item.confidence}/
            {item.resolution}
          </p>
          {item.reason ? (
            <p className="mt-0.5 text-[10px] leading-relaxed text-ink-faint">{item.reason}</p>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export function GraphDetailsPanel({
  repoId,
  selectedNodeId,
  details,
  selectedEdge,
  expanding,
  onSelectNode,
  onExpand,
}: GraphDetailsPanelProps) {
  if (selectedEdge) {
    return (
      <div className="space-y-4 p-4">
        <div>
          <h2 className="text-sm font-medium text-ink">Relationship</h2>
          <p className="mt-1 break-all font-mono text-[10px] text-ink-muted">
            {selectedEdge.source_path} → {selectedEdge.target_path}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-[10px]">
          <span className="rounded-full border border-ok/25 bg-ok/10 px-2 py-0.5 text-ok">
            resolved
          </span>
          <span className="rounded-full border border-line px-2 py-0.5 text-ink-muted">
            {selectedEdge.confidence}
          </span>
          <span className="text-ink-faint">
            {formatCount(selectedEdge.import_count)} import declaration
            {selectedEdge.import_count === 1 ? "" : "s"}
          </span>
        </div>

        <div>
          <p className="mb-2 text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">
            Import declarations
          </p>
          <DeclarationList edge={selectedEdge} />
        </div>

        <p className="text-[10px] leading-relaxed text-ink-faint">
          This is an import relationship from static analysis — not a verified function call.
        </p>
      </div>
    );
  }

  if (selectedNodeId === null) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center">
        <span className="flex size-10 items-center justify-center rounded-lg border border-line bg-surface-raised text-ink-faint">
          <Icon name="graph" className="size-4" />
        </span>
        <p className="text-sm text-ink">Select a node or edge</p>
        <p className="text-[11px] text-ink-faint">
          Click a file to inspect its dependencies, or an edge to see the import declarations.
        </p>
      </div>
    );
  }

  if (!details || details.id !== selectedNodeId || (!details.data && !details.error)) {
    return (
      <div className="space-y-3 p-4">
        <Skeleton className="h-5 w-2/3" />
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-20 w-full" />
      </div>
    );
  }

  if (details.error) {
    return (
      <p role="alert" className="p-4 text-xs text-danger">
        {details.error}
      </p>
    );
  }

  const node = details.data;
  if (!node) {
    return null;
  }

  const unresolved =
    node.external_imports + node.unresolved_imports + node.ambiguous_imports;

  return (
    <div className="space-y-4 p-4">
      <div>
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-sm font-medium text-ink" title={node.name}>
              {node.name}
            </h2>
            <p className="mt-0.5 break-all font-mono text-[10px] text-ink-faint">{node.path}</p>
          </div>
          <span className="shrink-0 rounded border border-line px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-ink-muted">
            {node.language ?? "text"}
          </span>
        </div>

        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px]">
          {node.is_isolated ? (
            <span className="rounded border border-line px-1.5 py-0.5 text-ink-faint">
              isolated
            </span>
          ) : null}
          {node.parse_status === "failed" ? (
            <span className="rounded border border-danger/25 bg-danger/10 px-1.5 py-0.5 text-danger">
              parse failed
            </span>
          ) : node.parse_status === "partial" ? (
            <span className="rounded border border-warn/25 bg-warn/10 px-1.5 py-0.5 text-warn">
              partial parse
            </span>
          ) : null}
        </div>
      </div>

      <dl className="grid grid-cols-2 gap-2 text-[11px]">
        {[
          ["Symbols", formatCount(node.symbol_count)],
          ["Size", formatBytes(node.size_bytes)],
          ["Incoming", formatCount(node.in_degree)],
          ["Outgoing", formatCount(node.out_degree)],
        ].map(([label, value]) => (
          <div key={label} className="rounded-lg border border-line bg-canvas/40 px-3 py-2">
            <dt className="text-[9px] uppercase tracking-[0.1em] text-ink-faint">{label}</dt>
            <dd className="mt-0.5 font-mono text-xs text-ink">{value}</dd>
          </div>
        ))}
      </dl>

      <div className="flex flex-wrap gap-2">
        <Link
          href={`/explorer?repo=${repoId}&path=${encodeURIComponent(node.path)}`}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-accent px-3 text-xs font-medium text-canvas transition-colors hover:bg-accent-strong"
        >
          Open in Code Explorer
          <Icon name="arrow-right" className="size-3.5" />
        </Link>
        <Link
          href={`/impact?repo=${repoId}&path=${encodeURIComponent(node.path)}`}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line px-3 text-xs font-medium text-ink-muted transition-colors hover:border-accent/40 hover:text-ink"
        >
          <Icon name="branch" className="size-3.5" />
          Analyze impact
        </Link>
        <Button
          variant="secondary"
          size="sm"
          disabled={expanding}
          onClick={() => onExpand(node.id)}
        >
          <Icon name="maximize" className="size-3.5" />
          {expanding ? "Expanding…" : "Expand neighborhood"}
        </Button>
      </div>

      <div>
        <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">
          Imported files ({node.outgoing.length})
        </p>
        {node.outgoing.length === 0 ? (
          <p className="mt-1 text-[11px] text-ink-faint">No resolved outgoing imports.</p>
        ) : (
          <ul className="mt-1.5 space-y-0.5">
            {node.outgoing.map((relationship) => (
              <li key={relationship.node.id}>
                <button
                  type="button"
                  onClick={() => onSelectNode(relationship.node)}
                  className="w-full rounded-md px-2 py-1 text-left transition-colors hover:bg-surface-raised"
                >
                  <span className="block truncate font-mono text-[10px] text-ink-muted">
                    {relationship.node.path}
                  </span>
                  <span className="text-[9px] text-ink-faint">
                    {relationship.import_count} import
                    {relationship.import_count === 1 ? "" : "s"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div>
        <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">
          Importing files ({node.incoming.length})
        </p>
        {node.incoming.length === 0 ? (
          <p className="mt-1 text-[11px] text-ink-faint">No resolved incoming imports.</p>
        ) : (
          <ul className="mt-1.5 space-y-0.5">
            {node.incoming.map((relationship) => (
              <li key={relationship.node.id}>
                <button
                  type="button"
                  onClick={() => onSelectNode(relationship.node)}
                  className="w-full rounded-md px-2 py-1 text-left transition-colors hover:bg-surface-raised"
                >
                  <span className="block truncate font-mono text-[10px] text-ink-muted">
                    {relationship.node.path}
                  </span>
                  <span className="text-[9px] text-ink-faint">
                    {relationship.import_count} import
                    {relationship.import_count === 1 ? "" : "s"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {unresolved > 0 || node.non_resolved.length > 0 ? (
        <details className="rounded-lg border border-line bg-canvas/40 p-2.5">
          <summary className="cursor-pointer text-[11px] text-ink-muted">
            Non-drawn imports: {node.non_resolved.length}
            <span className="ml-1 text-ink-faint">
              ({node.external_imports} external, {node.unresolved_imports} unresolved,{" "}
              {node.ambiguous_imports} ambiguous)
            </span>
          </summary>
          <ul className={cn("mt-2 space-y-1.5", node.non_resolved.length === 0 && "hidden")}>
            {node.non_resolved.map((item, index) => (
              <li key={`${item.module}-${item.imported_name ?? ""}-${item.line}-${index}`}>
                <p className="font-mono text-[10px] text-ink-muted">
                  {item.module}
                  {item.imported_name ? ` → ${item.imported_name}` : ""}
                </p>
                <p className="text-[9px] text-ink-faint">
                  {item.status} · line {item.line}
                  {item.reason ? ` · ${item.reason}` : ""}
                </p>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}
