"use client";

import { useCallback, useEffect, useState } from "react";

import { listRepositories, type RepositorySummary } from "@/lib/api/repos";
import { errorMessage } from "@/lib/format";

export interface RepositoriesResult {
  repositories: RepositorySummary[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

/**
 * Loads the repository list once and on demand.
 *
 * The initial request resolves through promise callbacks rather than a
 * synchronous `setState` in the effect body, which keeps React 19's
 * `set-state-in-effect` rule satisfied (see Phase 1 notes).
 */
export function useRepositories(): RepositoriesResult {
  const [repositories, setRepositories] = useState<RepositorySummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const data = await listRepositories();
      setRepositories(data);
      setError(null);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;

    listRepositories().then(
      (data) => {
        if (cancelled) {
          return;
        }
        setRepositories(data);
        setError(null);
        setLoading(false);
      },
      (caught: unknown) => {
        if (cancelled) {
          return;
        }
        setError(errorMessage(caught));
        setLoading(false);
      },
    );

    return () => {
      cancelled = true;
    };
  }, []);

  return { repositories, loading, error, refresh };
}
