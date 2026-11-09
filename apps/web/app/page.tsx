import type { Metadata } from "next";

import { ImportPlaceholder } from "@/components/dashboard/import-placeholder";
import { RecentRepositories } from "@/components/dashboard/recent-repositories";
import { RoadmapPanel } from "@/components/dashboard/roadmap-panel";
import { StatCard } from "@/components/dashboard/stat-card";
import { ApiStatusCard } from "@/components/system/api-status";
import { Badge } from "@/components/ui/badge";
import { PageHeader } from "@/components/ui/page-header";

export const metadata: Metadata = {
  title: "Dashboard",
};

export default function DashboardPage() {
  return (
    <div className="space-y-8">
      <PageHeader
        eyebrow="Workspace overview"
        title="Dashboard"
        description="Understand a codebase you have never seen: structure, dependencies and impact — kept entirely on this machine."
        actions={<Badge tone="accent">Phase 1 · Foundation</Badge>}
      />

      <section aria-label="Workspace metrics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Repositories"
          value="0"
          hint="No repositories imported"
          icon="repositories"
        />
        <StatCard
          label="Indexed files"
          value="—"
          hint="Available after indexing"
          icon="code"
        />
        <StatCard label="Symbols" value="—" hint="Available after parsing" icon="branch" />
        <StatCard label="Graph edges" value="—" hint="Available after analysis" icon="graph" />
      </section>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.65fr)_minmax(340px,1fr)]">
        <div className="space-y-6">
          <ImportPlaceholder />
          <RecentRepositories />
        </div>
        <div className="space-y-6">
          <ApiStatusCard />
          <RoadmapPanel />
        </div>
      </div>
    </div>
  );
}
