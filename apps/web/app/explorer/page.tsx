import type { Metadata } from "next";
import { Suspense } from "react";

import { ExplorerView } from "@/components/explorer/explorer-view";
import { PageHeader } from "@/components/ui/page-header";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = {
  title: "Code Explorer",
};

function ExplorerFallback() {
  return (
    <Panel className="p-6">
      <Skeleton className="h-9 w-56" />
      <div className="mt-4 grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
        <Skeleton className="h-72 w-full" />
        <Skeleton className="h-72 w-full" />
      </div>
    </Panel>
  );
}

export default function ExplorerPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace"
        title="Code Explorer"
        description="Browse indexed folders, search files and symbols, and read source with an AST-derived outline."
      />
      <Suspense fallback={<ExplorerFallback />}>
        <ExplorerView />
      </Suspense>
    </div>
  );
}
