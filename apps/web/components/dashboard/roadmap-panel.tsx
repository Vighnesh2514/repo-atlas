import { Badge } from "@/components/ui/badge";
import { Panel } from "@/components/ui/panel";

const capabilities = [
  {
    label: "Core",
    title: "Repository intelligence",
    detail: "Incremental indexing, symbols, imports and architecture graphs stay on this machine.",
  },
  {
    label: "Impact",
    title: "Dependency and call impact",
    detail: "File-level reverse dependencies and function-level callers with explicit confidence.",
  },
  {
    label: "Quality",
    title: "Test and coverage evidence",
    detail: "Static test impact, uncovered functions and imported runtime line coverage with freshness.",
  },
  {
    label: "AI",
    title: "Grounded, consent-gated review",
    detail: "Preview-first assistant and review flows; source evidence is sent only after explicit consent.",
  },
];

export function RoadmapPanel() {
  return (
    <Panel className="overflow-hidden">
      <div className="border-b border-line px-5 py-4">
        <h2 className="text-sm font-medium text-ink">What is included</h2>
        <p className="mt-0.5 text-[11px] text-ink-faint">
          v1.0 · local-first code intelligence
        </p>
      </div>
      <ul className="divide-y divide-line">
        {capabilities.map((item) => (
          <li key={item.label} className="flex items-start gap-3 px-5 py-3.5">
            <Badge tone="ok" className="mt-0.5 shrink-0 font-mono text-[10px]">
              {item.label}
            </Badge>
            <div className="min-w-0">
              <p className="text-xs font-medium text-ink">{item.title}</p>
              <p className="mt-0.5 text-[11px] leading-relaxed text-ink-faint">{item.detail}</p>
            </div>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
