import { Badge } from "@/components/ui/badge";
import { Panel } from "@/components/ui/panel";

const roadmap = [
  {
    phase: "Phase 2",
    title: "Repository explorer",
    detail: "Import, scan and browse local repositories.",
  },
  {
    phase: "Phase 3",
    title: "Code intelligence",
    detail: "AST symbols, imports, and resolution confidence.",
  },
  {
    phase: "Phase 4",
    title: "Architecture map",
    detail: "Interactive dependency graph with filters.",
  },
  {
    phase: "Phase 6",
    title: "AI assistant",
    detail: "Grounded answers with file and line citations.",
  },
];

export function RoadmapPanel() {
  return (
    <Panel className="overflow-hidden">
      <div className="border-b border-line px-5 py-4">
        <h2 className="text-sm font-medium text-ink">Build roadmap</h2>
        <p className="mt-0.5 text-[11px] text-ink-faint">Planned work — none of this is active</p>
      </div>
      <ul className="divide-y divide-line">
        {roadmap.map((item) => (
          <li key={item.phase} className="flex items-start gap-3 px-5 py-3.5">
            <Badge className="mt-0.5 shrink-0 font-mono text-[10px]">{item.phase}</Badge>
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
