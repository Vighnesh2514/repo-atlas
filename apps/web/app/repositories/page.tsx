import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/ui/placeholder-page";

export const metadata: Metadata = {
  title: "Repositories",
};

export default function RepositoriesPage() {
  return (
    <PlaceholderPage
      title="Repositories"
      description="Register a local repository, review its index status and reopen recent workspaces."
      phase="Phase 2"
      icon="repositories"
      planned={[
        "Import a local directory by path, with validation and duplicate detection.",
        "Ignore node_modules, .git, build output and secret-bearing files.",
        "Lazy directory tree with language and parse-status indicators.",
        "Index progress with counts for scanned, indexed and skipped files.",
      ]}
    />
  );
}
