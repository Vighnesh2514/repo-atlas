import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/ui/placeholder-page";

export const metadata: Metadata = {
  title: "Architecture Map",
};

export default function ArchitecturePage() {
  return (
    <PlaceholderPage
      title="Architecture Map"
      description="Explore file dependencies as an interactive graph, with verified and estimated relationships clearly separated."
      phase="Phase 4"
      icon="graph"
      planned={[
        "React Flow canvas with deterministic layout and zoom controls.",
        "Click a node to inspect inbound and outbound relationships.",
        "Filter by language, edge kind and confidence; search to highlight matches.",
        "Focus mode for a node and its N-hop neighbourhood.",
      ]}
    />
  );
}
