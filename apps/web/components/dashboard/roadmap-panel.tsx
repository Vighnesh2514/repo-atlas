import { Badge } from "@/components/ui/badge";
import { Panel } from "@/components/ui/panel";

const roadmap = [
  {
    phase: "8.1",
    title: "Git change intelligence",
    detail: "Secure read-only status, changed files, diffs and bounded local history.",
    delivered: true,
  },
  {
    phase: "8.2",
    title: "Change impact analysis",
    detail: "Changed symbols, reverse dependencies, chains, test suggestions and freshness.",
    delivered: true,
  },
  {
    phase: "8.3",
    title: "Grounded AI review",
    detail: "Preview-first, consented reviews with evidence-validated structured findings.",
    delivered: true,
  },
  {
    phase: "8.4",
    title: "Review reports",
    detail: "Validated Markdown and versioned JSON export from completed reviews.",
    delivered: true,
  },
];

export function RoadmapPanel() {
  return (
    <Panel className="overflow-hidden">
      <div className="border-b border-line px-5 py-4">
        <h2 className="text-sm font-medium text-ink">Build roadmap</h2>
        <p className="mt-0.5 text-[11px] text-ink-faint">Phase 8 complete · 8.4 is the newest milestone</p>
      </div>
      <ul className="divide-y divide-line">
        {roadmap.map((item) => (
          <li key={item.phase} className="flex items-start gap-3 px-5 py-3.5">
            <Badge
              tone={item.delivered ? "ok" : "neutral"}
              className="mt-0.5 shrink-0 font-mono text-[10px]"
            >
              {item.phase}
            </Badge>
            <div className="min-w-0">
              <p className="text-xs font-medium text-ink">
                {item.title}
                {item.delivered ? <span className="ml-1.5 text-[10px] text-ok">delivered</span> : null}
              </p>
              <p className="mt-0.5 text-[11px] leading-relaxed text-ink-faint">{item.detail}</p>
            </div>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
