import { expect, type APIRequestContext, type APIResponse } from "@playwright/test";

export type RepositoryStatus = "new" | "indexing" | "ready" | "error";

export interface Repository {
  id: number;
  name: string;
  root_path: string;
  is_git: boolean;
  status: RepositoryStatus;
  file_count: number;
  directory_count: number;
  supported_file_count: number;
  symbol_count: number;
  import_count: number;
  dependency_count: number;
  index_generation: number;
}

export interface ScanRun {
  id: number;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  files_indexed: number;
  files_parsed: number;
  symbols_extracted: number;
  error_message: string | null;
}

export interface TreeEntry {
  type: "directory" | "file";
  name: string;
  path: string;
  size_bytes?: number | null;
  language?: string | null;
  parse_status?: string | null;
  skip_reason?: string | null;
}

interface ErrorEnvelope {
  error?: { code?: string; message?: string };
}

function normalizePath(value: string): string {
  return value.replace(/\//g, "\\").toLowerCase();
}

export async function readError(response: APIResponse): Promise<ErrorEnvelope> {
  try {
    return (await response.json()) as ErrorEnvelope;
  } catch {
    return {};
  }
}

export async function listRepositories(api: APIRequestContext): Promise<Repository[]> {
  const response = await api.get("/api/v1/repos");
  expect(response.status(), await response.text()).toBe(200);
  const body = (await response.json()) as { repositories: Repository[] };
  return body.repositories;
}

export async function findRepositoryByPath(
  api: APIRequestContext,
  rootPath: string,
): Promise<Repository | undefined> {
  const target = normalizePath(rootPath);
  return (await listRepositories(api)).find(
    (repository) => normalizePath(repository.root_path) === target,
  );
}

export async function registerRepository(
  api: APIRequestContext,
  repoPath: string,
): Promise<Repository> {
  const response = await api.post("/api/v1/repos", { data: { path: repoPath } });
  expect(response.status(), await response.text()).toBe(201);
  return (await response.json()) as Repository;
}

export async function getScanRun(
  api: APIRequestContext,
  repoId: number,
): Promise<ScanRun | null> {
  const response = await api.get(`/api/v1/repos/${repoId}/index`);
  expect(response.status(), await response.text()).toBe(200);
  const body = (await response.json()) as { run: ScanRun | null };
  return body.run;
}

export async function waitForScan(
  api: APIRequestContext,
  repoId: number,
  timeout = 90_000,
): Promise<ScanRun> {
  let last: ScanRun | null = null;
  await expect
    .poll(
      async () => {
        last = await getScanRun(api, repoId);
        return last?.status ?? "pending";
      },
      { timeout, intervals: [250, 500, 1_000] },
    )
    .toMatch(/^(completed|failed|cancelled)$/);

  if (!last) {
    throw new Error(`No scan run was recorded for repository ${repoId}.`);
  }
  return last;
}

export async function startScan(api: APIRequestContext, repoId: number): Promise<void> {
  const response = await api.post(`/api/v1/repos/${repoId}/index`);
  expect([202, 409], await response.text()).toContain(response.status());
}

async function getScanState(
  api: APIRequestContext,
  repoId: number,
): Promise<{ exists: boolean; run: ScanRun | null }> {
  const response = await api.get(`/api/v1/repos/${repoId}/index`);
  if (response.status() === 404) {
    return { exists: false, run: null };
  }
  expect(response.status(), await response.text()).toBe(200);
  const body = (await response.json()) as { run: ScanRun | null };
  return { exists: true, run: body.run };
}

/**
 * Delete a repository only after its scan has reached a terminal state.
 *
 * A missing scan run is not the same as a missing repository: unscanned
 * repositories still have to be deleted. A scan wait timeout is never
 * swallowed: if the scan is still queued/running, teardown fails explicitly
 * with the repository id and current status instead of issuing a DELETE that
 * the backend will reject (or racing the scanner).
 */
export async function deleteRepositorySafely(
  api: APIRequestContext,
  repoId: number,
): Promise<void> {
  let state = await getScanState(api, repoId);
  if (!state.exists) {
    return;
  }

  if (state.run && (state.run.status === "queued" || state.run.status === "running")) {
    try {
      await waitForScan(api, repoId, 60_000);
    } catch (error) {
      state = await getScanState(api, repoId).catch(() => ({ exists: false, run: null }));
      if (!state.exists) {
        return;
      }
      if (state.run && (state.run.status === "queued" || state.run.status === "running")) {
        throw new Error(
          `Cannot delete repository ${repoId}: its scan is still ${state.run.status} after 60s; ` +
            `refusing to delete while scanning. Original wait error: ${String(error)}`,
        );
      }
    }
  }

  const response = await api.delete(`/api/v1/repos/${repoId}`);
  if ([204, 404].includes(response.status())) {
    return;
  }
  if (response.status() === 409) {
    state = await getScanState(api, repoId);
    if (!state.exists) {
      return;
    }
    if (state.run && (state.run.status === "queued" || state.run.status === "running")) {
      throw new Error(
        `Cannot delete repository ${repoId}: its scan is ${state.run.status}; refusing to delete while scanning.`,
      );
    }
    const retry = await api.delete(`/api/v1/repos/${repoId}`);
    if ([204, 404].includes(retry.status())) {
      return;
    }
    throw new Error(
      `Delete repository ${repoId} failed after a 409 retry with HTTP ${retry.status()}: ` +
        `${await retry.text()}`,
    );
  }
  throw new Error(
    `Delete repository ${repoId} failed with HTTP ${response.status()}: ${await response.text()}`,
  );
}

export async function deleteAllRepositories(api: APIRequestContext): Promise<void> {
  for (const repository of await listRepositories(api)) {
    await deleteRepositorySafely(api, repository.id);
  }
}

export async function getTree(
  api: APIRequestContext,
  repoId: number,
  directory = "",
): Promise<TreeEntry[]> {
  const response = await api.get(`/api/v1/repos/${repoId}/tree`, {
    params: { path: directory },
  });
  expect(response.status(), await response.text()).toBe(200);
  const body = (await response.json()) as { entries: TreeEntry[] };
  return body.entries;
}
