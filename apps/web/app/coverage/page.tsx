import type { Metadata } from "next";
import { Suspense } from "react";

import { CoverageView } from "@/components/coverage/coverage-view";
import { PageHeader } from "@/components/ui/page-header";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = {
  title: "Coverage Evidence",
};

function CoverageFallback() {
  return (
    <Panel className="p-6">
      <Skeleton className="h-9 w-56" />
      <Skeleton className="mt-4 h-24 w-full" />
      <Skeleton className="mt-4 h-[420px] w-full" />
    </Panel>
  );
}

export default function CoveragePage() {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace"
        title="Coverage Evidence"
        description="Import aggregate coverage.py/Cobertura XML or LCOV reports, map executed lines to indexed functions, and compare runtime-observed coverage with static potential tests. Coverage import never executes tests."
      />
      <Suspense fallback={<CoverageFallback />}>
        <CoverageView />
      </Suspense>
    </div>
  );
}
