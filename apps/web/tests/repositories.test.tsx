import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ImportForm } from "@/components/repositories/import-form";
import { RepositoriesView } from "@/components/repositories/repositories-view";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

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

