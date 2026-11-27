import type { Metadata } from "next";
import { Suspense } from "react";

import { ChangesView } from "@/components/changes/changes-view";
import { PageHeader } from "@/components/ui/page-header";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = {
  title: "Git Changes",
};

function ChangesFallback() {
  return (
    <Panel className="p-6">
      <Skeleton className="h-9 w-56" />
      <Skeleton className="mt-4 h-[540px] w-full" />
    </Panel>
  );
}

export default function ChangesPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace"
        title="Git Changes"
        description="Inspect the working tree, staged changes, untracked files and recent local history without modifying the repository."
      />
      <Suspense fallback={<ChangesFallback />}>
        <ChangesView />
      </Suspense>
    </div>
  );
}
