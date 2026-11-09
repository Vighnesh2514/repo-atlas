"use client";

import { StatCard } from "@/components/dashboard/stat-card";
import { formatCount } from "@/lib/format";
import { useRepositories } from "@/lib/hooks/use-repositories";

export function WorkspaceMetrics() {
  const { repositories, loading } = useRepositories();

  const files = repositories.reduce((total, repo) => total + repo.file_count, 0);
  const symbols = repositories.reduce((total, repo) => total + repo.symbol_count, 0);
  const dependencies = repositories.reduce((total, repo) => total + repo.dependency_count, 0);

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
        label="Symbols"
        value={loading ? "—" : formatCount(symbols)}
        hint="Classes, functions and methods"
        icon="branch"
      />
      <StatCard
        label="Dependencies"
        value={loading ? "—" : formatCount(dependencies)}
        hint="Resolved local imports"
        icon="graph"
      />
    </section>
  );
}
