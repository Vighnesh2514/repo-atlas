import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ImportForm } from "@/components/repositories/import-form";
import { RepositoriesView } from "@/components/repositories/repositories-view";
import { RepositoryCard } from "@/components/repositories/repository-card";
import { progressDetail } from "@/components/repositories/scan-progress";
import {
  isStaleRun,
  type RepositorySummary,
  type ScanProgress,
  type ScanRun,
} from "@/lib/api/repos";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

function scanRoute(status: string, overrides: Record<string, unknown> = {}) {
  return {
    id: 10,
    repo_id: 1,
    status,
    trigger: "manual",
    started_at: null,
    finished_at: null,
    files_seen: 12,
    files_indexed: 3,
    directories_seen: 2,
    skipped_directories: 0,
    skipped_files: 0,
    truncated: false,
    error_message: null,
    files_parsed: 0,
    files_parse_failed: 0,
    symbols_extracted: 0,
    imports_extracted: 0,
    dependencies_resolved: 0,
    ...overrides,
  };
}

function progressFixture(overrides: Record<string, unknown> = {}) {
  return {
    repo_id: 1,
    run_id: 42,
    status: "running",
    phase: "queued",
    phase_label: "Queued",
    started_at: "2026-12-02T10:00:00.000Z",
    elapsed_seconds: 4.2,
    files_discovered: null,
    files_hashed: null,
    files_staged: null,
    files_parsed: null,
    files_parse_failed: null,
    symbols_extracted: null,
    imports_extracted: null,
    dependencies_resolved: null,
    cancellation_requested: false,
    publication_started: false,
    error_code: null,
    error_message: null,
    ...overrides,
  };
}

describe("RepositoriesView", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders registered repositories with their metadata", async () => {
    installFetch([
      (url, init) =>
        url.endsWith("/api/v1/repos") && !init?.method
          ? jsonResponse({
              repositories: [
                repositoryFixture(),
                repositoryFixture({
                  id: 2,
                  name: "legacy-tool",
                  root_path: "C:\\projects\\legacy-tool",
                  status: "new",
                  file_count: 0,
                  directory_count: 0,
                  total_size_bytes: 0,
                  last_indexed_at: null,
                }),
              ],
              total: 2,
            })
          : undefined,
    ]);

    render(<RepositoriesView />);

    expect(await screen.findByText("sample-repo")).toBeInTheDocument();
    expect(screen.getByText("legacy-tool")).toBeInTheDocument();
    expect(screen.getByText("Ready")).toBeInTheDocument();
    expect(screen.getByText("Not scanned")).toBeInTheDocument();

    const openLinks = screen.getAllByRole("link", { name: /open/i });
    expect(openLinks[0]).toHaveAttribute("href", "/explorer?repo=1");
    expect(screen.getByText("C:\\projects\\sample-repo")).toBeInTheDocument();
  });

  it("shows an empty state when nothing is registered", async () => {
    installFetch([
      (url, init) =>
        url.endsWith("/api/v1/repos") && !init?.method
          ? jsonResponse({ repositories: [], total: 0 })
          : undefined,
    ]);

    render(<RepositoriesView />);

    expect(await screen.findByText("No repositories registered")).toBeInTheDocument();
  });

  it("shows a retryable error when the list cannot be loaded", async () => {
    let attempts = 0;
    installFetch([
      (url, init) => {
        if (url.endsWith("/api/v1/repos") && !init?.method) {
          attempts += 1;
          return attempts === 1
            ? Promise.resolve(
                jsonResponse({ error: { code: "boom", message: "List failed." } }, 500),
              )
            : jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        return undefined;
      },
    ]);

    render(<RepositoriesView />);

    expect(await screen.findByText("List failed.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /try again/i }));

    expect(await screen.findByText("sample-repo")).toBeInTheDocument();
  });

  it("scans a repository and polls until completion", async () => {
    let statusPolls = 0;
    installFetch([
      (url, init) => {
        if (url.endsWith("/api/v1/repos") && !init?.method) {
          return jsonResponse({
            repositories: [
              repositoryFixture({ status: "new", file_count: 0, last_indexed_at: null }),
            ],
            total: 1,
          });
        }
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 10, status: "queued" }, 202);
        }
        if (url.endsWith("/index")) {
          statusPolls += 1;
          return jsonResponse({
            run: scanRoute(statusPolls >= 2 ? "completed" : "running", {
              files_parsed: statusPolls >= 2 ? 3 : 3,
              symbols_extracted: statusPolls >= 2 ? 8 : 8,
            }),
          });
        }
        return undefined;
      },
    ]);

    render(<RepositoriesView />);

    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));

    expect(await screen.findByText(/parsing 3 files · 8 symbols/i)).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.queryByText(/parsing 3 files/i)).not.toBeInTheDocument();
    });
  });

  it("removes a repository only after confirmation", async () => {
    const deleteCalls: string[] = [];
    installFetch([
      (url, init) => {
        if (url.endsWith("/api/v1/repos") && !init?.method) {
          return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        if (init?.method === "DELETE") {
          deleteCalls.push(url);
          return new Response(null, { status: 204 });
        }
        return undefined;
      },
    ]);

    render(<RepositoriesView />);

    await userEvent.click(await screen.findByRole("button", { name: /remove sample-repo/i }));
    expect(deleteCalls).toHaveLength(0);

    await userEvent.click(screen.getByRole("button", { name: /confirm/i }));

    await waitFor(() => expect(deleteCalls).toHaveLength(1));
    expect(deleteCalls[0]).toContain("/api/v1/repos/1");
  });
});

describe("RepositoriesView live progress", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function progressRoutes(live: Record<string, unknown>) {
    return (url: string, init?: RequestInit) => {
      if (url.endsWith("/index") && init?.method === "POST") {
        return jsonResponse({ run_id: 42, status: "queued" }, 202);
      }
      if (url.endsWith("/scan/progress")) {
        return jsonResponse(live);
      }
      if (url.endsWith("/index")) {
        return jsonResponse({ run: scanRoute("running", { id: 42 }) });
      }
      if (url.endsWith("/api/v1/repos") && !init?.method) {
        return jsonResponse({
          repositories: [
            repositoryFixture({ status: "new", file_count: 0, last_indexed_at: null }),
          ],
          total: 1,
        });
      }
      return undefined;
    };
  }

  it("shows hashing progress with a real denominator", async () => {
    installFetch([
      progressRoutes(
        progressFixture({
          phase: "hashing",
          phase_label: "Checking file changes…",
          files_discovered: 100,
          files_hashed: 40,
        }),
      ),
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));

    expect(await screen.findByText("Checking file changes…")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: /checking file changes/i });
    expect(bar).toHaveAttribute("aria-valuenow", "40");
    expect(bar).toHaveAttribute("aria-valuemax", "100");
    expect(screen.getByText(/40 of 100 files checked/i)).toBeInTheDocument();
  });

  it("counts parse failures towards parsing progress", async () => {
    installFetch([
      progressRoutes(
        progressFixture({
          phase: "parsing",
          phase_label: "Analyzing source files…",
          files_staged: 10,
          files_parsed: 3,
          files_parse_failed: 1,
          symbols_extracted: 8,
          imports_extracted: 2,
        }),
      ),
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));

    const bar = await screen.findByRole("progressbar", { name: /analyzing source files/i });
    expect(bar).toHaveAttribute("aria-valuenow", "4");
    expect(bar).toHaveAttribute("aria-valuemax", "10");
    expect(
      screen.getByText(/4 of 10 files analyzed · 8 symbols · 2 imports/i),
    ).toBeInTheDocument();
  });

  it("stays indeterminate when no denominator exists", async () => {
    installFetch([
      progressRoutes(
        progressFixture({
          phase: "discovering",
          phase_label: "Discovering repository files…",
          files_discovered: 5,
        }),
      ),
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));

    const bar = await screen.findByRole("progressbar", {
      name: /discovering repository files/i,
    });
    expect(bar).not.toHaveAttribute("aria-valuenow");
    expect(bar).toHaveAttribute("aria-valuetext", "5 files found so far");
  });

  it("keeps polling when the progress endpoint is unavailable", async () => {
    installFetch([
      (url, init) => {
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 42, status: "queued" }, 202);
        }
        if (url.endsWith("/index")) {
          return jsonResponse({ run: scanRoute("running", { id: 42 }) });
        }
        if (url.endsWith("/api/v1/repos") && !init?.method) {
          return jsonResponse({
            repositories: [
              repositoryFixture({ status: "new", file_count: 0, last_indexed_at: null }),
            ],
            total: 1,
          });
        }
        return undefined;
      },
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));

    expect(await screen.findByText(/scanning/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /cancel scan/i })).toBeEnabled();
  });

  it("announces a requested cancellation without faking a terminal state", () => {
    render(
      <RepositoryCard
        repository={
          repositoryFixture({ status: "indexing" }) as unknown as RepositorySummary
        }
        run={scanRoute("running", { id: 42 }) as unknown as ScanRun}
        progress={
          progressFixture({
            phase: "publishing",
            phase_label: "Publishing the updated index…",
            publication_started: true,
            cancellation_requested: true,
          }) as unknown as ScanProgress
        }
        canCancel
        onScan={() => {}}
        onCancel={() => {}}
        onDelete={() => {}}
      />,
    );

    expect(screen.getByRole("status")).toHaveTextContent(/cancellation requested/i);
    expect(screen.getByRole("status")).toHaveTextContent(/published index stays available/i);
  });

  it("never derives a percentage for phases without a denominator", () => {
    for (const phase of ["discovering", "classifying", "staging", "resolving_imports", "publishing"]) {
      const detail = progressDetail(
        progressFixture({ phase, files_discovered: 12, files_staged: 8 }) as unknown as ScanProgress,
      );
      expect(detail.percent).toBeNull();
    }
  });
});

describe("RepositoriesView cancellation", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  function repoStatusRoute() {
    return (url: string, init?: RequestInit) =>
      url.endsWith("/api/v1/repos") && !init?.method
        ? jsonResponse({
            repositories: [
              repositoryFixture({ status: "new", file_count: 0, last_indexed_at: null }),
            ],
            total: 1,
          })
        : undefined;
  }

  it("cancels the exact run id and shows the cancelling state", async () => {
    const cancelBodies: string[] = [];
    const cancelUrls: string[] = [];
    let polls = 0;
    installFetch([
      (url, init) => {
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 42, status: "queued" }, 202);
        }
        if (url.endsWith("/scan/cancel") && init?.method === "POST") {
          cancelUrls.push(url);
          cancelBodies.push(String(init.body));
          return jsonResponse({ status: "cancelling", repo_id: 1, run_id: 42 }, 202);
        }
        if (url.endsWith("/index")) {
          polls += 1;
          return jsonResponse({
            run: scanRoute(polls >= 3 ? "cancelled" : "running", { id: 42 }),
          });
        }
        return repoStatusRoute()(url, init);
      },
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));

    const cancelButton = await screen.findByRole("button", { name: /cancel scan/i });
    await userEvent.click(cancelButton);

    expect(await screen.findByRole("button", { name: /cancelling/i })).toBeDisabled();
    expect(cancelUrls[0]).toContain("/api/v1/repos/1/scan/cancel");
    expect(JSON.parse(cancelBodies[0] ?? "{}")).toEqual({ run_id: 42 });

    expect(
      await screen.findByText(/scan cancelled/i, {}, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /cancel scan/i })).not.toBeInTheDocument();
  });

  it("ignores repeated cancellation clicks", async () => {
    const cancelCalls: string[] = [];
    const cancelResponse = deferred<Response>();
    installFetch([
      (url, init) => {
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 42, status: "queued" }, 202);
        }
        if (url.endsWith("/scan/cancel") && init?.method === "POST") {
          cancelCalls.push(url);
          return cancelResponse.promise;
        }
        if (url.endsWith("/index")) {
          return jsonResponse({ run: scanRoute("running", { id: 42 }) });
        }
        return repoStatusRoute()(url, init);
      },
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));
    const button = await screen.findByRole("button", { name: /cancel scan/i });

    fireEvent.click(button);
    fireEvent.click(button);

    await waitFor(() => expect(cancelCalls).toHaveLength(1));
    cancelResponse.resolve(
      jsonResponse({ status: "cancelling", repo_id: 1, run_id: 42 }, 202),
    );
  });

  it.each(["cancelled", "completed", "failed"] as const)(
    "stops polling after a %s terminal state",
    async (status) => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      let polls = 0;
      installFetch([
        (url, init) => {
          if (url.endsWith("/index") && init?.method === "POST") {
            return jsonResponse({ run_id: 42, status: "queued" }, 202);
          }
          if (url.endsWith("/index")) {
            polls += 1;
            return jsonResponse({
              run: scanRoute(polls >= 2 ? status : "running", {
                id: 42,
                error_message: status === "failed" ? "Scan failed safely." : null,
              }),
            });
          }
          return repoStatusRoute()(url, init);
        },
      ]);

      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      render(<RepositoriesView />);
      await user.click(await screen.findByRole("button", { name: /^scan$/i }));
      await vi.advanceTimersByTimeAsync(2500);

      const settled = polls;
      await vi.advanceTimersByTimeAsync(5000);
      expect(polls).toBe(settled);
    },
  );

  it("keeps polling after a too-late response and shows the real outcome", async () => {
    let polls = 0;
    installFetch([
      (url, init) => {
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 42, status: "queued" }, 202);
        }
        if (url.endsWith("/scan/cancel") && init?.method === "POST") {
          return jsonResponse(
            {
              error: {
                code: "scan_cancellation_too_late",
                message: "Publication has started; the scan will finish atomically.",
              },
            },
            409,
          );
        }
        if (url.endsWith("/index")) {
          polls += 1;
          return jsonResponse({
            run: scanRoute(polls >= 3 ? "completed" : "running", { id: 42 }),
          });
        }
        return repoStatusRoute()(url, init);
      },
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));
    await userEvent.click(await screen.findByRole("button", { name: /cancel scan/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/can no longer be cancelled/i);
    await waitFor(
      () => expect(screen.queryByRole("button", { name: /cancel scan/i })).not.toBeInTheDocument(),
      { timeout: 5000 },
    );
    expect(screen.queryByText(/scan cancelled/i)).not.toBeInTheDocument();
  });

  it("refreshes scan state after a stale run response", async () => {
    let statusCalls = 0;
    installFetch([
      (url, init) => {
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 42, status: "queued" }, 202);
        }
        if (url.endsWith("/scan/cancel") && init?.method === "POST") {
          return jsonResponse(
            { error: { code: "stale_scan_run", message: "That scan is no longer active." } },
            409,
          );
        }
        if (url.endsWith("/index")) {
          statusCalls += 1;
          return jsonResponse({ run: scanRoute("running", { id: 42 }) });
        }
        return repoStatusRoute()(url, init);
      },
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));
    await userEvent.click(await screen.findByRole("button", { name: /cancel scan/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/no longer current/i);
    await waitFor(() => expect(statusCalls).toBeGreaterThanOrEqual(3));
    expect(await screen.findByRole("button", { name: /cancel scan/i })).toBeEnabled();
  });

  it("refreshes state when there is no active scan", async () => {
    installFetch([
      (url, init) => {
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 42, status: "queued" }, 202);
        }
        if (url.endsWith("/scan/cancel") && init?.method === "POST") {
          return jsonResponse(
            { error: { code: "no_active_scan", message: "No active scan to cancel." } },
            409,
          );
        }
        if (url.endsWith("/index")) {
          return jsonResponse({ run: scanRoute("running", { id: 42 }) });
        }
        return repoStatusRoute()(url, init);
      },
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));
    await userEvent.click(await screen.findByRole("button", { name: /cancel scan/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/no active scan/i);
    expect(await screen.findByRole("button", { name: /cancel scan/i })).toBeEnabled();
  });

  it("does not mark the scan cancelled when the cancellation request fails", async () => {
    installFetch([
      (url, init) => {
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 42, status: "queued" }, 202);
        }
        if (url.endsWith("/scan/cancel") && init?.method === "POST") {
          return Promise.reject(new TypeError("network down"));
        }
        if (url.endsWith("/index")) {
          return jsonResponse({ run: scanRoute("running", { id: 42 }) });
        }
        return repoStatusRoute()(url, init);
      },
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));
    await userEvent.click(await screen.findByRole("button", { name: /cancel scan/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/network request failed/i);
    expect(screen.queryByText(/scan cancelled/i)).not.toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /cancel scan/i })).toBeEnabled();
  });

  it("ignores a delayed cancellation response after a newer run starts", async () => {
    const cancelResponse = deferred<Response>();
    let polls = 0;
    installFetch([
      (url, init) => {
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 42, status: "queued" }, 202);
        }
        if (url.endsWith("/scan/cancel") && init?.method === "POST") {
          return cancelResponse.promise;
        }
        if (url.endsWith("/index")) {
          polls += 1;
          return jsonResponse({ run: scanRoute("running", { id: polls >= 2 ? 43 : 42 }) });
        }
        return repoStatusRoute()(url, init);
      },
    ]);

    render(<RepositoriesView />);
    await userEvent.click(await screen.findByRole("button", { name: /^scan$/i }));
    await userEvent.click(await screen.findByRole("button", { name: /cancel scan/i }));

    await waitFor(() => expect(polls).toBeGreaterThanOrEqual(2));
    cancelResponse.resolve(
      jsonResponse({ status: "cancelling", repo_id: 1, run_id: 42 }, 202),
    );

    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /cancelling/i })).not.toBeInTheDocument(),
    );
    expect(await screen.findByRole("button", { name: /cancel scan/i })).toBeEnabled();
  });

  it("stops polling after unmount", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let polls = 0;
    installFetch([
      (url, init) => {
        if (url.endsWith("/index") && init?.method === "POST") {
          return jsonResponse({ run_id: 42, status: "queued" }, 202);
        }
        if (url.endsWith("/index")) {
          polls += 1;
          return jsonResponse({ run: scanRoute("running", { id: 42 }) });
        }
        return repoStatusRoute()(url, init);
      },
    ]);

    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const view = render(<RepositoriesView />);
    await user.click(await screen.findByRole("button", { name: /^scan$/i }));
    await vi.advanceTimersByTimeAsync(900);
    expect(polls).toBeGreaterThanOrEqual(1);

    view.unmount();
    const settled = polls;
    await vi.advanceTimersByTimeAsync(5000);
    expect(polls).toBe(settled);
  });

  it("treats a smaller run id as stale", () => {
    const older = scanRoute("completed", { id: 41 }) as unknown as ScanRun;
    const current = scanRoute("running", { id: 42 }) as unknown as ScanRun;

    expect(isStaleRun(42, older)).toBe(true);
    expect(isStaleRun(42, current)).toBe(false);
    expect(isStaleRun(undefined, older)).toBe(false);
    expect(isStaleRun(42, null)).toBe(false);
  });
});

describe("ImportForm", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("registers a path and reports success", async () => {
    const imported = vi.fn();
    const bodies: Array<string | undefined> = [];

    installFetch([
      (url, init) => {
        if (url.endsWith("/api/v1/repos") && init?.method === "POST") {
          bodies.push(init.body as string | undefined);
          return jsonResponse(repositoryFixture(), 201);
        }
        return undefined;
      },
    ]);

    render(<ImportForm onImported={imported} />);

    await userEvent.type(
      screen.getByLabelText(/local repository path/i),
      "C:\\projects\\sample-repo",
    );
    await userEvent.click(screen.getByRole("button", { name: /import repository/i }));

    expect(await screen.findByText(/sample-repo registered/i)).toBeInTheDocument();
    expect(imported).toHaveBeenCalledTimes(1);
    expect(JSON.parse(bodies[0] ?? "{}")).toEqual({ path: "C:\\projects\\sample-repo" });
  });

  it("shows the API validation error", async () => {
    installFetch([
      (url, init) =>
        url.endsWith("/api/v1/repos") && init?.method === "POST"
          ? jsonResponse(
              {
                error: {
                  code: "repository_exists",
                  message: "This repository is already registered.",
                },
              },
              409,
            )
          : undefined,
    ]);

    render(<ImportForm />);

    await userEvent.type(screen.getByLabelText(/local repository path/i), "C:\\dup");
    await userEvent.click(screen.getByRole("button", { name: /import repository/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/already registered/i);
  });

  it("requires a path before submitting", async () => {
    installFetch([]);
    render(<ImportForm />);

    await userEvent.click(screen.getByRole("button", { name: /import repository/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/enter an absolute folder path/i);
  });
});

