import type { Metadata } from "next";

import { ImportCta } from "@/components/dashboard/import-cta";
import { CurrentRepositoryPanel } from "@/components/dashboard/current-repository";
import { RecentRepositories } from "@/components/dashboard/recent-repositories";
import { RoadmapPanel } from "@/components/dashboard/roadmap-panel";
import { WorkspaceMetrics } from "@/components/dashboard/workspace-metrics";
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
        description="Understand a codebase you have never seen: structure, dependencies and impact are analyzed locally. AI source transmission is opt-in and consent-gated."
        actions={<Badge tone="accent">Phase 8.4 · Complete</Badge>}
      />

      <WorkspaceMetrics />

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.65fr)_minmax(340px,1fr)]">
        <div className="space-y-6">
          <CurrentRepositoryPanel />
          <ImportCta />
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
