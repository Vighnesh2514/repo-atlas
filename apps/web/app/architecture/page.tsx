import type { Metadata } from "next";

import { ArchitectureView } from "@/components/architecture/architecture-view";
import { PageHeader } from "@/components/ui/page-header";

export const metadata: Metadata = {
  title: "Architecture Map",
};

export default function ArchitecturePage() {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace"
        title="Architecture Map"
        description="Explore file dependencies as a directed graph built from static analysis. Only resolved local imports are drawn; unresolved and external declarations are counted separately."
      />
      <ArchitectureView />
    </div>
  );
}
