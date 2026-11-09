"use client";

import { StatCard } from "@/components/dashboard/stat-card";
import { formatCount } from "@/lib/format";
import { useRepositories } from "@/lib/hooks/use-repositories";

export function WorkspaceMetrics() {
  const { repositories, loading } = useRepositories();

  const files = repositories.reduce((total, repo) => total + repo.file_count, 0);
  const directories = repositories.reduce((total, repo) => total + repo.directory_count, 0);
  const supported = repositories.reduce((total, repo) => total + repo.supported_file_count, 0);

  return (
    <section aria-label="Workspace metrics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <StatCard
        label="Repositories"
        value={loading ? "—" : formatCount(repositories.length)}
        hint={loading ? "Loading…" : "Registered locally"}
        icon="repositories"
      />
      <StatCard
        label="Indexed files"
        value={loading ? "—" : formatCount(files)}
        hint="Across all repositories"
        icon="code"
      />
      <StatCard
        label="Directories"
        value={loading ? "—" : formatCount(directories)}
        hint="Including empty folders"
        icon="folder"
      />
      <StatCard
        label="Supported files"
        value={loading ? "—" : formatCount(supported)}
        hint="JS, TS and Python"
        icon="branch"
      />
    </section>
  );
}
