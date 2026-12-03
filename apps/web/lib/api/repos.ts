/**
 * Repository API client with runtime validation.
 *
 * A 200 response is never trusted blindly: every field the UI renders is
 * checked here so a backend change fails loudly instead of rendering "undefined".
 */

import { ApiError, apiFetch } from "@/lib/api/client";

export type RepositoryStatus = "new" | "indexing" | "ready" | "error";

export interface RepositorySummary {
  id: number;
  name: string;
  root_path: string;
  is_git: boolean;
  git_branch: string | null;
  status: RepositoryStatus;
  created_at: string;
  last_indexed_at: string | null;
  index_generation: number;
  file_count: number;
  directory_count: number;
  supported_file_count: number;
  total_size_bytes: number;
  symbol_count: number;
  import_count: number;
  dependency_count: number;
}

export interface ScanRun {
  id: number;
  repo_id: number;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  trigger: string;
  started_at: string | null;
  finished_at: string | null;
  files_seen: number;
  files_indexed: number;
  directories_seen: number;
  skipped_directories: number;
  skipped_files: number;
  truncated: boolean;
  error_message: string | null;
  files_parsed: number;
  files_parse_failed: number;
  symbols_extracted: number;
  imports_extracted: number;
  dependencies_resolved: number;
}

/**
 * Live progress is operational telemetry, separate from the final run
 * statistics in {@link ScanRun}. Counters are ``null`` when the stage has not
 * produced them yet; the UI must not substitute zeros or invent percentages.
 */
export interface ScanProgress {
  repo_id: number;
  run_id: number;
  status: string;
  phase: string;
  phase_label: string;
  started_at: string | null;
  elapsed_seconds: number | null;
  files_discovered: number | null;
  files_hashed: number | null;
  files_staged: number | null;
  files_parsed: number | null;
  files_parse_failed: number | null;
  symbols_extracted: number | null;
  imports_extracted: number | null;
  dependencies_resolved: number | null;
  cancellation_requested: boolean;
  publication_started: boolean;
  error_code: string | null;
  error_message: string | null;
}

export interface TreeEntry {
  type: "directory" | "file";
  name: string;
  path: string;
  size_bytes?: number;
  ext?: string;
  language?: string | null;
  parse_status?: string;
  skip_reason?: string | null;
  file_count?: number;
  directory_count?: number;
  child_count?: number;
}

export interface TreeResponse {
  repo_id: number;
  path: string;
  indexed: boolean;
  entries: TreeEntry[];
}

export interface FileContent {
  repo_id: number;
  path: string;
  name: string;
  language: string | null;
  extension: string;
  size_bytes: number;
  line_count: number;
  content: string;
  parse_status: string;
  parse_error: string | null;
  symbol_count: number;
  import_count: number;
}

export interface SearchResult {
  name: string;
  path: string;
  size_bytes: number;
  language: string | null;
}

export interface DirectoryListing {
  path: string;
  parent: string | null;
  directories: Array<{ name: string; path: string }>;
  truncated: boolean;
}

export interface RootsResponse {
  roots: Array<{ label: string; path: string }>;
  home: string | null;
}

function asRecord(value: unknown, what: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ApiError(`Unexpected ${what} response from the API.`);
  }
  return value as Record<string, unknown>;
}

function asString(value: unknown, what: string): string {
  if (typeof value !== "string") {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asNumber(value: unknown, what: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asBoolean(value: unknown, what: string): boolean {
  if (typeof value !== "boolean") {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function asNullableString(value: unknown, what: string): string | null {
  return value === null ? null : asString(value, what);
}

function asNullableNumber(value: unknown, what: string): number | null {
  return value === null ? null : asNumber(value, what);
}

function asArray(value: unknown, what: string): unknown[] {
  if (!Array.isArray(value)) {
    throw new ApiError(`The API returned an invalid ${what}.`);
  }
  return value;
}

function parseRepository(value: unknown): RepositorySummary {
  const record = asRecord(value, "repository");
  return {
    id: asNumber(record.id, "repository id"),
    name: asString(record.name, "repository name"),
    root_path: asString(record.root_path, "repository path"),
    is_git: asBoolean(record.is_git, "git flag"),
    git_branch: asNullableString(record.git_branch, "git branch"),
    status: asString(record.status, "repository status") as RepositoryStatus,
    created_at: asString(record.created_at, "creation timestamp"),
    last_indexed_at: asNullableString(record.last_indexed_at, "index timestamp"),
    index_generation: asNumber(record.index_generation, "index generation"),
    file_count: asNumber(record.file_count, "file count"),
    directory_count: asNumber(record.directory_count, "directory count"),
    supported_file_count: asNumber(record.supported_file_count, "supported file count"),
    total_size_bytes: asNumber(record.total_size_bytes, "total size"),
    symbol_count: asNumber(record.symbol_count, "symbol count"),
    import_count: asNumber(record.import_count, "import count"),
    dependency_count: asNumber(record.dependency_count, "dependency count"),
  };
}

export function parseScanRun(value: unknown): ScanRun {
  const record = asRecord(value, "scan run");
  return {
    id: asNumber(record.id, "run id"),
    repo_id: asNumber(record.repo_id, "run repository id"),
    status: asString(record.status, "run status") as ScanRun["status"],
    trigger: asString(record.trigger, "run trigger"),
    started_at: asNullableString(record.started_at, "run start time"),
    finished_at: asNullableString(record.finished_at, "run end time"),
    files_seen: asNumber(record.files_seen, "files seen"),
    files_indexed: asNumber(record.files_indexed, "files indexed"),
    directories_seen: asNumber(record.directories_seen, "directories seen"),
    skipped_directories: asNumber(record.skipped_directories, "skipped directories"),
    skipped_files: asNumber(record.skipped_files, "skipped files"),
    truncated: asBoolean(record.truncated, "truncated flag"),
    error_message: asNullableString(record.error_message, "run error"),
    files_parsed: asNumber(record.files_parsed, "files parsed"),
    files_parse_failed: asNumber(record.files_parse_failed, "parse failures"),
    symbols_extracted: asNumber(record.symbols_extracted, "symbols extracted"),
    imports_extracted: asNumber(record.imports_extracted, "imports extracted"),
    dependencies_resolved: asNumber(record.dependencies_resolved, "dependencies resolved"),
  };
}

export function parseScanProgress(value: unknown): ScanProgress {
  const record = asRecord(value, "scan progress");
  return {
    repo_id: asNumber(record.repo_id, "progress repository id"),
    run_id: asNumber(record.run_id, "progress run id"),
    status: asString(record.status, "progress status"),
    phase: asString(record.phase, "progress phase"),
    phase_label: asString(record.phase_label, "progress phase label"),
    started_at: asNullableString(record.started_at, "progress start time"),
    elapsed_seconds: asNullableNumber(record.elapsed_seconds, "progress elapsed time"),
    files_discovered: asNullableNumber(record.files_discovered, "discovered files"),
    files_hashed: asNullableNumber(record.files_hashed, "hashed files"),
    files_staged: asNullableNumber(record.files_staged, "staged files"),
    files_parsed: asNullableNumber(record.files_parsed, "parsed files"),
    files_parse_failed: asNullableNumber(record.files_parse_failed, "parse failures"),
    symbols_extracted: asNullableNumber(record.symbols_extracted, "symbols extracted"),
    imports_extracted: asNullableNumber(record.imports_extracted, "imports extracted"),
    dependencies_resolved: asNullableNumber(
      record.dependencies_resolved,
      "dependencies resolved",
    ),
    cancellation_requested: asBoolean(
      record.cancellation_requested,
      "cancellation requested flag",
    ),
    publication_started: asBoolean(
      record.publication_started,
      "publication started flag",
    ),
    error_code: asNullableString(record.error_code, "progress error code"),
    error_message: asNullableString(record.error_message, "progress error message"),
  };
}

function parseTreeEntry(value: unknown): TreeEntry {
  const record = asRecord(value, "tree entry");
  const type = asString(record.type, "entry type");
  if (type !== "file" && type !== "directory") {
    throw new ApiError("The API returned an unknown tree entry type.");
  }

  const entry: TreeEntry = {
    type,
    name: asString(record.name, "entry name"),
    path: asString(record.path, "entry path"),
  };

  if (type === "file") {
    entry.size_bytes = asNumber(record.size_bytes, "file size");
    entry.ext = typeof record.ext === "string" ? record.ext : "";
    entry.language = asNullableString(record.language, "file language");
    entry.parse_status = typeof record.parse_status === "string" ? record.parse_status : undefined;
    entry.skip_reason = asNullableString(record.skip_reason, "skip reason");
  } else {
    entry.file_count = asNumber(record.file_count, "directory file count");
    entry.directory_count = asNumber(record.directory_count, "directory child count");
    entry.child_count = asNumber(record.child_count, "directory item count");
  }

  return entry;
}

export async function listRepositories(): Promise<RepositorySummary[]> {
  const payload = asRecord(await apiFetch<unknown>("/api/v1/repos"), "repository list");
  return asArray(payload.repositories, "repository list").map(parseRepository);
}

export async function getRepository(repoId: number): Promise<RepositorySummary> {
  return parseRepository(await apiFetch<unknown>(`/api/v1/repos/${repoId}`));
}

export async function importRepository(path: string): Promise<RepositorySummary> {
  return parseRepository(
    await apiFetch<unknown>("/api/v1/repos", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    }),
  );
}

export async function deleteRepository(repoId: number): Promise<void> {
  await apiFetch<unknown>(`/api/v1/repos/${repoId}`, { method: "DELETE" });
}

export async function startScan(repoId: number): Promise<{ run_id: number; status: string }> {
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/index`, { method: "POST" }),
    "scan start",
  );
  return {
    run_id: asNumber(record.run_id, "run id"),
    status: asString(record.status, "run status"),
  };
}

export interface ScanCancelResult {
  status: "cancelling";
  repo_id: number;
  run_id: number;
}

/**
 * True when ``run`` belongs to a scan older than the one already known for the
 * repository. Run ids increase monotonically, so a smaller id is a delayed
 * response for a superseded scan and must not overwrite newer state.
 */
export function isStaleRun(knownRunId: number | undefined, run: ScanRun | null): boolean {
  return run !== null && knownRunId !== undefined && run.id < knownRunId;
}

export async function cancelScan(repoId: number, runId: number): Promise<ScanCancelResult> {
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/scan/cancel`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ run_id: runId }),
    }),
    "scan cancel",
  );
  return {
    status: asString(record.status, "cancel status") as "cancelling",
    repo_id: asNumber(record.repo_id, "cancel repository id"),
    run_id: asNumber(record.run_id, "cancel run id"),
  };
}

export async function getScanProgress(repoId: number): Promise<ScanProgress | null> {
  const response = await apiFetch<unknown>(`/api/v1/repos/${repoId}/scan/progress`);
  return response === null ? null : parseScanProgress(response);
}

export async function getScanStatus(repoId: number): Promise<ScanRun | null> {
  const payload = asRecord(await apiFetch<unknown>(`/api/v1/repos/${repoId}/index`), "scan status");
  return payload.run === null ? null : parseScanRun(payload.run);
}

export async function fetchTree(repoId: number, path: string): Promise<TreeResponse> {
  const params = new URLSearchParams({ path });
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/tree?${params.toString()}`),
    "file tree",
  );
  return {
    repo_id: asNumber(payload.repo_id, "tree repository id"),
    path: asString(payload.path, "tree path"),
    indexed: asBoolean(payload.indexed, "indexed flag"),
    entries: asArray(payload.entries, "tree entries").map(parseTreeEntry),
  };
}

export async function fetchFile(repoId: number, path: string): Promise<FileContent> {
  const params = new URLSearchParams({ path });
  const record = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/file?${params.toString()}`),
    "file",
  );
  return {
    repo_id: asNumber(record.repo_id, "file repository id"),
    path: asString(record.path, "file path"),
    name: asString(record.name, "file name"),
    language: asNullableString(record.language, "file language"),
    extension: asString(record.extension, "file extension"),
    size_bytes: asNumber(record.size_bytes, "file size"),
    line_count: asNumber(record.line_count, "line count"),
    content: asString(record.content, "file content"),
    parse_status: asString(record.parse_status, "parse status"),
    parse_error: asNullableString(record.parse_error, "parse error"),
    symbol_count: asNumber(record.symbol_count, "file symbol count"),
    import_count: asNumber(record.import_count, "file import count"),
  };
}

export async function searchFiles(repoId: number, query: string): Promise<SearchResult[]> {
  const params = new URLSearchParams({ q: query, limit: "20" });
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/repos/${repoId}/search?${params.toString()}`),
    "search results",
  );
  return asArray(payload.results, "search results").map((value) => {
    const record = asRecord(value, "search result");
    return {
      name: asString(record.name, "result name"),
      path: asString(record.path, "result path"),
      size_bytes: asNumber(record.size_bytes, "result size"),
      language: asNullableString(record.language, "result language"),
    };
  });
}

export async function listRoots(): Promise<RootsResponse> {
  const payload = asRecord(await apiFetch<unknown>("/api/v1/fs/roots"), "roots");
  return {
    roots: asArray(payload.roots, "roots").map((value) => {
      const record = asRecord(value, "root");
      return {
        label: asString(record.label, "root label"),
        path: asString(record.path, "root path"),
      };
    }),
    home: asNullableString(payload.home, "home directory"),
  };
}

export async function listDirectories(path: string): Promise<DirectoryListing> {
  const params = new URLSearchParams({ path });
  const payload = asRecord(
    await apiFetch<unknown>(`/api/v1/fs/directories?${params.toString()}`),
    "directory listing",
  );
  return {
    path: asString(payload.path, "listing path"),
    parent: asNullableString(payload.parent, "parent path"),
    directories: asArray(payload.directories, "directory entries").map((value) => {
      const record = asRecord(value, "directory entry");
      return {
        name: asString(record.name, "directory name"),
        path: asString(record.path, "directory path"),
      };
    }),
    truncated: asBoolean(payload.truncated, "truncated flag"),
  };
}
