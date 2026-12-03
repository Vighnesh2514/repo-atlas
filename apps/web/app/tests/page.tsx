import type { Metadata } from "next";
import { Suspense } from "react";

import { TestImpactView } from "@/components/tests/test-impact-view";
import { PageHeader } from "@/components/ui/page-header";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = {
  title: "Test Impact",
};

function TestImpactFallback() {
  return (
    <Panel className="p-6">
      <Skeleton className="h-9 w-56" />
      <Skeleton className="mt-4 h-24 w-full" />
      <Skeleton className="mt-4 h-[420px] w-full" />
    </Panel>
  );
}

export default function TestsPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace"
        title="Test Impact"
        description="Discover tests, map them to production functions through the verified call graph, and assess explainable change risk. Static analysis identifies potential coverage and potential impact, not guaranteed runtime execution."
      />
      <Suspense fallback={<TestImpactFallback />}>
        <TestImpactView />
      </Suspense>
    </div>
  );
}
