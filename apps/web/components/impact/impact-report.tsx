"use client";

import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import type { ImpactNode, ImpactReport } from "@/lib/api/impact";
import { formatCount } from "@/lib/format";
import { cn } from "@/lib/utils/cn";

function sourceHref(
  repoId: number,
  path: string,
  line?: number | null,
  endLine?: number | null,
): string {
  const params = new URLSearchParams({ repo: String(repoId), path });
  if (line) {
    params.set("line", String(line));
  }
  if (endLine) {
    params.set("endLine", String(endLine));
  }
  return `/explorer?${params.toString()}`;
}

function ScoreBadge({ score }: { score: number }) {
  const tone = score >= 80 ? "danger" : score >= 50 ? "warn" : "neutral";
  return (
    <Badge tone={tone} title="Heuristic ordering score, not a probability.">
      impact {score}
    </Badge>
  );
}

function Chain({ chain }: { chain: string[] }) {
  if (chain.length <= 1) {
    return null;
  }
  return (
    <p className="mt-1 break-all font-mono text-[9px] leading-4 text-ink-faint">
      {chain.join(" → ")}
    </p>
  );
}

export function ImpactSummaryCards({ report }: { report: ImpactReport }) {
  const { summary, meta } = report;
  const returnedAffected = summary.affected_count;
  const totalDiscovered = summary.affected_total;
  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
      {[
        {
          label: "Affected files",
          value: formatCount(returnedAffected),
          detail:
            totalDiscovered > returnedAffected
              ? `${formatCount(totalDiscovered)} discovered in closure`
              : "All discovered files returned",
        },
        {
          label: "Direct dependents",
          value: formatCount(summary.direct_count),
          detail:
            summary.direct_available > summary.direct_count
              ? `${formatCount(summary.direct_available)} direct available`
              : "Immediate importers",
        },
        {
          label: "Indirect dependents",
          value: formatCount(summary.indirect_count),
          detail: summary.partial
            ? "Returned subset; closure bounded"
            : `Maximum depth reached: ${summary.max_depth_reached}`,
        },
        {
          label: "Potential tests",
          value: formatCount(summary.test_count),
          detail: "Path and dependency heuristics",
        },
        {
          label: "Cycle groups",
          value: summary.cycle_detected ? formatCount(report.cycle_groups.length) : "0",
          detail: summary.cycle_detected ? "Static cycle detected" : "No cycle detected",
        },
      ].map((item) => (
        <Panel key={item.label} className="p-3.5">
          <p className="text-[9px] uppercase tracking-[0.12em] text-ink-faint">{item.label}</p>
          <p className="mt-1 text-xl font-semibold tabular-nums text-ink">{item.value}</p>
          <p className="mt-1 text-[10px] text-ink-faint">{item.detail}</p>
        </Panel>
      ))}
      {meta.limited ? (
        <p className="flex gap-2 rounded-panel border border-warn/25 bg-warn/10 px-3.5 py-2.5 text-[11px] leading-5 text-warn sm:col-span-2 xl:col-span-5">
          <Icon name="alert" className="mt-0.5 size-3.5 shrink-0" />
          <span>
            <strong className="font-medium">Results are partial.</strong>{" "}
            {meta.suggestion ??
              "Counts are returned counts, not complete coverage. Increase the depth or node limit to inspect more of the dependency closure."}
          </span>
        </p>
      ) : null}
    </div>
  );
}

function DependentItem({
  item,
  repoId,
  onAnalyze,
}: {
  item: ImpactNode;
  repoId: number;
  onAnalyze: (path: string) => void;
}) {
  return (
    <li className="rounded-lg border border-line bg-canvas/40 p-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={item.direct ? "ok" : "neutral"}>
          {item.direct ? "direct" : `depth ${item.depth}`}
        </Badge>
        <ScoreBadge score={item.score} />
        {item.is_test ? <Badge tone="warn">test candidate</Badge> : null}
        {item.symbol_match ? <Badge tone="accent">symbol match</Badge> : null}
        {item.symbol_match_ambiguous ? (
          <Badge tone="warn">ambiguous symbol name</Badge>
        ) : null}
        {item.in_cycle ? <Badge tone="danger">cycle</Badge> : null}
      </div>

      <p className="mt-2 break-all font-mono text-[11px] text-ink">{item.path}</p>
      <Chain chain={item.dependency_chain} />

      {item.imported_names.length > 0 ? (
        <p className="mt-1 text-[10px] text-ink-muted">
          Imports:{" "}
          <span className="font-mono text-ink-faint">{item.imported_names.join(", ")}</span>
        </p>
      ) : null}
      {item.dependency_target ? (
        <p className="mt-1 text-[10px] text-ink-faint">
          Depends on <span className="font-mono">{item.dependency_target}</span>
        </p>
      ) : null}
      {item.symbol_match_reason ? (
        <p className="mt-1 text-[10px] text-accent-strong">{item.symbol_match_reason}</p>
      ) : null}

      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Link
          href={sourceHref(repoId, item.path)}
          target="_blank"
          rel="noreferrer"
          className="inline-flex h-7 items-center gap-1 rounded-md border border-line px-2 text-[10px] text-ink-muted transition-colors hover:border-accent/40 hover:text-ink"
        >
          <Icon name="code" className="size-3" />
          Open source
        </Link>
        <Button variant="ghost" size="sm" onClick={() => onAnalyze(item.path)}>
          <Icon name="branch" className="size-3" />
          Analyze this file
        </Button>
      </div>

      <details className="mt-2 rounded-md border border-line bg-surface/50 px-2 py-1.5">
        <summary className="cursor-pointer text-[10px] text-ink-faint">
          Why this score
        </summary>
        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[9px] leading-4 text-ink-faint">
          {item.score_factors.map((factor, index) => (
            <li key={`${index}-${factor}`}>{factor}</li>
          ))}
        </ul>
      </details>
    </li>
  );
}

export function ImpactDependentList({
  title,
  description,
  items,
  repoId,
  emptyMessage,
  onAnalyze,
  totalKnown,
  partial,
  testId,
}: {
  title: string;
  description: string;
  items: ImpactNode[];
  repoId: number;
  emptyMessage: string;
  onAnalyze: (path: string) => void;
  totalKnown?: number;
  partial?: boolean;
  testId?: string;
}) {
  const countLabel =
    totalKnown !== undefined && totalKnown > items.length
      ? `${items.length} returned / ${totalKnown} known`
      : partial
        ? `${items.length} returned`
        : formatCount(items.length);
  return (
    <Panel className="overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-medium text-ink">{title}</h2>
          <p className="mt-0.5 text-[10px] text-ink-faint">{description}</p>
        </div>
        <Badge tone={partial ? "warn" : "neutral"}>{countLabel}</Badge>
      </div>
      {items.length === 0 ? (
        <p className="px-4 py-5 text-[11px] text-ink-faint">{emptyMessage}</p>
      ) : (
        <ul data-testid={testId} className="space-y-2 p-3">
          {items.map((item) => (
            <DependentItem
              key={`${item.id}-${item.path}`}
              item={item}
              repoId={repoId}
              onAnalyze={onAnalyze}
            />
          ))}
        </ul>
      )}
    </Panel>
  );
}

export function ImpactTestCandidates({
  report,
  onAnalyze,
}: {
  report: ImpactReport;
  onAnalyze: (path: string) => void;
}) {
  return (
    <Panel className="overflow-hidden">
      <div className="border-b border-line px-4 py-3">
        <h2 className="text-sm font-medium text-ink">Potentially relevant tests</h2>
        <p className="mt-0.5 text-[10px] leading-4 text-ink-faint">
          These are path and reverse-dependency candidates. They are not proof that a test
          covers the selected code.
        </p>
      </div>
      {report.test_candidates.length === 0 ? (
        <p className="px-4 py-5 text-[11px] text-ink-faint">
          No test-shaped files appear in the resolved reverse dependency closure.
        </p>
      ) : (
        <ul className="divide-y divide-line">
          {report.test_candidates.map((item) => (
            <li key={`${item.id}-${item.path}`} className="px-4 py-3">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone="warn">test candidate</Badge>
                <Badge tone="neutral">
                  {item.direct ? "direct" : `depth ${item.depth}`}
                </Badge>
                <ScoreBadge score={item.score} />
              </div>
              <p className="mt-1.5 break-all font-mono text-[11px] text-ink">{item.path}</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[9px] leading-4 text-ink-faint">
                {item.test_reasons.map((reason, index) => (
                  <li key={`${index}-${reason}`}>{reason}</li>
                ))}
              </ul>
              <Link
                href={sourceHref(report.repo_id, item.path)}
                target="_blank"
                rel="noreferrer"
                className="mt-2 inline-flex items-center gap-1 text-[10px] text-accent hover:text-accent-strong"
              >
                Open source
                <Icon name="arrow-right" className="size-3" />
              </Link>
              <Button variant="ghost" size="sm" className="mt-2" onClick={() => onAnalyze(item.path)}>
                <Icon name="branch" className="size-3" />
                Analyze this file
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

export function ImpactNodeDetails({
  report,
  node,
  onAnalyze,
}: {
  report: ImpactReport;
  node: ImpactNode | null;
  onAnalyze: (path: string) => void;
}) {
  if (!node) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center">
        <span className="flex size-10 items-center justify-center rounded-lg border border-line bg-surface-raised text-ink-faint">
          <Icon name="branch" className="size-4" />
        </span>
        <p className="text-sm text-ink">Select a graph node</p>
        <p className="text-[11px] text-ink-faint">
          Click a file in the impact graph to inspect its dependency chain and score.
        </p>
      </div>
    );
  }

  const symbol = report.selected_symbol;
  const isSeed = node.id === report.seed.id;
  const href = sourceHref(
    report.repo_id,
    node.path,
    isSeed && symbol ? symbol.start_line : null,
    isSeed && symbol ? symbol.end_line : null,
  );

  return (
    <div className="space-y-4 p-4">
      <div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone={isSeed ? "accent" : node.direct ? "ok" : "neutral"}>
            {isSeed ? "selected file" : node.direct ? "direct" : `depth ${node.depth}`}
          </Badge>
          {!isSeed ? <ScoreBadge score={node.score} /> : null}
          {node.is_test ? <Badge tone="warn">test candidate</Badge> : null}
          {node.symbol_match ? <Badge tone="accent">symbol match</Badge> : null}
          {node.symbol_match_ambiguous ? (
            <Badge tone="warn">ambiguous symbol name</Badge>
          ) : null}
          {node.in_cycle ? <Badge tone="danger">cycle</Badge> : null}
        </div>
        <p className="mt-2 break-all font-mono text-[11px] text-ink">{node.path}</p>
        <p className="mt-1 text-[10px] text-ink-faint">
          {node.language ?? "unknown language"} · {node.symbol_count} symbols ·{" "}
          {node.in_degree} inbound / {node.out_degree} outbound
        </p>
      </div>

      {isSeed && symbol ? (
        <div className="rounded-lg border border-accent/25 bg-accent/5 p-2.5">
          <p className="text-[10px] font-medium text-ink">
            {symbol.kind} {symbol.qualname}
          </p>
          <p className="mt-1 font-mono text-[9px] text-ink-faint">
            lines {symbol.start_line}-{symbol.end_line}
          </p>
          {report.selected_symbol_ambiguous ? (
            <p className="mt-2 text-[10px] leading-4 text-warn">
              This symbol name appears {report.selected_symbol_duplicate_count} times in
              this file. Import-name matches are ambiguous and receive no unique-match
              score bonus.
            </p>
          ) : null}
        </div>
      ) : null}

      {!isSeed ? (
        <>
          <div>
            <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">
              Dependency chain
            </p>
            <p className="mt-1 break-all font-mono text-[10px] leading-5 text-ink-muted">
              {node.dependency_chain.join(" → ")}
            </p>
          </div>
          {node.dependency_imports.length > 0 ? (
            <div>
              <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">
                Imports from {node.dependency_target}
              </p>
              <ul className="mt-1 space-y-1">
                {node.dependency_imports.map((item, index) => (
                  <li
                    key={`${item.module}-${item.imported_name ?? ""}-${item.line}-${index}`}
                    className="rounded border border-line bg-canvas/40 px-2 py-1 font-mono text-[9px] text-ink-muted"
                  >
                    {item.module}
                    {item.imported_name ? ` → ${item.imported_name}` : ""} · line{" "}
                    {item.line}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          <details className="rounded-lg border border-line bg-canvas/40 p-2.5">
            <summary className="cursor-pointer text-[10px] text-ink-faint">
              Score factors
            </summary>
            <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[9px] leading-4 text-ink-faint">
              {node.score_factors.map((factor, index) => (
                <li key={`${index}-${factor}`}>{factor}</li>
              ))}
            </ul>
          </details>
        </>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Link
          href={href}
          target="_blank"
          rel="noreferrer"
          className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-accent px-3 text-xs font-medium text-canvas transition-colors hover:bg-accent-strong"
        >
          Open source
          <Icon name="arrow-right" className="size-3.5" />
        </Link>
        {!isSeed ? (
          <Button variant="secondary" size="sm" onClick={() => onAnalyze(node.path)}>
            <Icon name="branch" className="size-3.5" />
            Analyze this file
          </Button>
        ) : null}
      </div>
    </div>
  );
}

export function ImpactLimitations({ report }: { report: ImpactReport }) {
  return (
    <details className="rounded-panel border border-line bg-surface px-4 py-3">
      <summary className={cn("cursor-pointer text-[11px] font-medium text-ink-muted")}>
        Analysis limitations and cycle evidence
      </summary>
      <ul className="mt-2 list-disc space-y-1 pl-4 text-[10px] leading-4 text-ink-faint">
        {report.limitations.map((item, index) => (
          <li key={`${index}-${item}`}>{item}</li>
        ))}
      </ul>
      {report.cycle_groups.length > 0 ? (
        <div className="mt-3 border-t border-line pt-2">
          <p className="text-[10px] font-medium text-ink-muted">Cycle groups</p>
          <ul className="mt-1 space-y-1">
            {report.cycle_groups.map((group, index) => (
              <li key={`${index}-${group.join("|")}`} className="font-mono text-[9px] text-ink-faint">
                {group.join(" ↔ ")}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </details>
  );
}
