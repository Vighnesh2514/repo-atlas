"use client";

import { useCallback, useEffect, useState } from "react";

import type { RepositorySummary } from "@/lib/api/repos";
import { useRepositories } from "@/lib/hooks/use-repositories";

const STORAGE_KEY = "repoatlas.selected-repository";

function readStoredRepositoryId(): number | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) {
      return null;
    }
    const value = Number(raw);
    return Number.isInteger(value) && value > 0 ? value : null;
  } catch {
    return null;
  }
}

function storeRepositoryId(repoId: number): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.setItem(STORAGE_KEY, String(repoId));
  } catch {
    // Local storage can be unavailable in privacy modes; selection still works
    // for the current page through the URL/state fallback.
  }
}

export interface RepositorySelection {
  repositories: RepositorySummary[];
  repository: RepositorySummary | null;
  selectRepository: (repoId: number) => void;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

/**
 * Shared repository-selection state.
 *
 * URL `repo` parameters take precedence for pages that support them; otherwise
 * the last selection is restored from local storage and falls back to the first
 * registered repository. No global state library is needed.
 */
export function useRepositorySelection(
  preferredRepoId: number | null = null,
): RepositorySelection {
  const { repositories, loading, error, refresh } = useRepositories();
  const [storedRepoId, setStoredRepoId] = useState<number | null>(
    readStoredRepositoryId,
  );

  const preferred =
    preferredRepoId !== null &&
    Number.isInteger(preferredRepoId) &&
    preferredRepoId > 0
      ? preferredRepoId
      : null;

  const repository =
    repositories.find((item) => item.id === preferred) ??
    repositories.find((item) => item.id === storedRepoId) ??
    repositories[0] ??
    null;
  const repositoryId = repository?.id ?? null;

  const selectRepository = useCallback((repoId: number) => {
    if (!Number.isInteger(repoId) || repoId <= 0) {
      return;
    }
    setStoredRepoId(repoId);
    storeRepositoryId(repoId);
  }, []);

  useEffect(() => {
    if (repositoryId !== null) {
      storeRepositoryId(repositoryId);
    }
  }, [repositoryId]);

  return {
    repositories,
    repository,
    selectRepository,
    loading,
    error,
    refresh,
  };
}
