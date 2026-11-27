import type { Metadata } from "next";
import { Suspense } from "react";

import { ImpactView } from "@/components/impact/impact-view";
import { PageHeader } from "@/components/ui/page-header";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = {
  title: "Impact Analysis",
};

function ImpactFallback() {
  return (
    <Panel className="p-6">
      <Skeleton className="h-9 w-56" />
      <Skeleton className="mt-4 h-24 w-full" />
      <Skeleton className="mt-4 h-[420px] w-full" />
    </Panel>
  );
}

export default function ImpactPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace"
        title="Impact Analysis"
        description="Trace files that depend on a selected file through resolved local imports, including indirect dependents, cycles, symbol-name matches and potential test candidates."
      />
      <Suspense fallback={<ImpactFallback />}>
        <ImpactView />
      </Suspense>
    </div>
  );
}
