import { Icon } from "@/components/ui/icons";
import { Skeleton } from "@/components/ui/skeleton";
import type { GraphStatistics, TopFile } from "@/lib/api/graph";
import { formatCount } from "@/lib/format";

interface GraphStatsPanelProps {
  statistics: GraphStatistics | null;
  limited: boolean;
}

function TopList({ title, items }: { title: string; items: TopFile[] }) {
  return (
    <div>
      <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">{title}</p>
      {items.length === 0 ? (
        <p className="mt-1.5 text-[11px] text-ink-faint">No resolved dependencies.</p>
      ) : (
        <ul className="mt-1.5 space-y-1">
          {items.slice(0, 6).map((item) => (
            <li key={item.id} className="flex items-center gap-2 text-[11px]">
              <span className="min-w-0 flex-1 truncate font-mono text-ink-muted" title={item.path}>
                {item.path}
              </span>
              <span className="shrink-0 font-mono text-[10px] text-ink-faint">{item.count}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function GraphStatsPanel({ statistics, limited }: GraphStatsPanelProps) {
  if (!statistics) {
    return (
      <div className="space-y-3 p-4">
        <Skeleton className="h-4 w-2/3" />
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-16 w-full" />
      </div>
    );
  }

  return (
    <div className="space-y-4 p-4">
      <div>
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-medium text-ink">Graph statistics</h2>
          <span className="rounded-full border border-line px-2 py-0.5 text-[10px] text-ink-faint">
            Static analysis
          </span>
        </div>
        <p className="mt-1 text-[11px] leading-relaxed text-ink-faint">
          Calculated from resolved local imports only. External, unresolved and ambiguous
          declarations are counted separately and never drawn as edges.
        </p>
      </div>

      <dl className="grid grid-cols-2 gap-2">
        {[
          ["Files", statistics.files],
          ["Resolved deps", statistics.resolved_pairs],
          ["Isolated files", statistics.isolated_files],
          ["Components", statistics.weak_components],
        ].map(([label, value]) => (
          <div key={String(label)} className="rounded-lg border border-line bg-canvas/40 px-3 py-2">
            <dt className="text-[9px] uppercase tracking-[0.1em] text-ink-faint">{label}</dt>
            <dd className="mt-0.5 font-mono text-sm text-ink">{formatCount(Number(value))}</dd>
          </div>
        ))}
      </dl>

      <div className="space-y-1.5 rounded-lg border border-line bg-canvas/40 p-3 text-[11px]">
        <div className="flex items-center justify-between">
          <span className="text-ink-faint">Resolved declarations</span>
          <span className="font-mono text-ink-muted">
            {formatCount(statistics.resolved_imports)}
          </span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-ink-faint">External imports</span>
          <span className="font-mono text-ink-muted">{formatCount(statistics.external_imports)}</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-ink-faint">Unresolved imports</span>
          <span className="font-mono text-warn">{formatCount(statistics.unresolved_imports)}</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-ink-faint">Ambiguous imports</span>
          <span className="font-mono text-warn">{formatCount(statistics.ambiguous_imports)}</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-ink-faint">Parse issues</span>
          <span className="font-mono text-ink-muted">{formatCount(statistics.parse_error_files)}</span>
        </div>
      </div>

      <TopList title="Most depended on" items={statistics.top_inbound} />
      <TopList title="Highest outgoing dependencies" items={statistics.top_outbound} />

      <div>
        <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">
          Languages
        </p>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {Object.entries(statistics.languages).map(([language, count]) => (
            <span
              key={language}
              className="rounded border border-line bg-surface-raised px-1.5 py-0.5 text-[10px] text-ink-muted"
            >
              {language} <span className="font-mono text-ink-faint">{count}</span>
            </span>
          ))}
        </div>
      </div>

      {limited ? (
        <p className="flex gap-2 rounded-lg border border-warn/25 bg-warn/10 p-2.5 text-[11px] leading-relaxed text-warn">
          <Icon name="alert" className="mt-0.5 size-3.5 shrink-0" />
          The current view is limited. Labels and statistics still describe the full repository;
          narrow the graph to see more relationships.
        </p>
      ) : null}
    </div>
  );
}
