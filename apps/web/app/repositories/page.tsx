import type { Metadata } from "next";

import { RepositoriesView } from "@/components/repositories/repositories-view";
import { PageHeader } from "@/components/ui/page-header";

export const metadata: Metadata = {
  title: "Repositories",
};

export default function RepositoriesPage() {
  return (
    <div className="space-y-8">
      <PageHeader
        eyebrow="Workspace"
        title="Repositories"
        description="Register a local repository, scan its structure, and open it in the code explorer."
      />
      <RepositoriesView />
    </div>
  );
}
