import { Badge } from "@/components/ui/badge";
import { Panel } from "@/components/ui/panel";

const roadmap = [
  {
    phase: "Phase 4",
    title: "Architecture map",
    detail: "Interactive dependency graph with filters and neighborhoods.",
    delivered: true,
  },
  {
    phase: "Phase 5.1–5.3",
    title: "Retrieval and AI foundation",
    detail: "Search, validated evidence, context construction, providers and consent.",
    delivered: true,
  },
  {
    phase: "Phase 6",
    title: "AI assistant",
    detail: "Grounded answers, previews, citations and follow-up questions.",
    delivered: true,
  },
  {
    phase: "Phase 7",
    title: "Transitive impact analysis",
    detail: "Reverse dependency closure, depth, cycles, symbols and test candidates.",
    delivered: true,
  },
  {
    phase: "Phase 8.1",
    title: "Git change intelligence",
    detail: "Secure read-only status, changed files, diffs and bounded local history.",
    delivered: true,
  },
  {
    phase: "Phase 9",
    title: "Hardening and release",
    detail: "Accessibility, performance validation and release polish.",
  },
];

export function RoadmapPanel() {
  return (
    <Panel className="overflow-hidden">
      <div className="border-b border-line px-5 py-4">
        <h2 className="text-sm font-medium text-ink">Build roadmap</h2>
        <p className="mt-0.5 text-[11px] text-ink-faint">Phase 8.1 is the newest phase</p>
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
