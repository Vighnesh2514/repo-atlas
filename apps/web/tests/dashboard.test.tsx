import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import DashboardPage from "@/app/page";
import { ApiHealthProvider } from "@/components/system/api-status";

const HEALTHY_PAYLOAD = {
  status: "ok",
  service: "repo-atlas-api",
  version: "0.1.0",
} as const;

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function renderDashboard() {
  return render(
    <ApiHealthProvider>
      <DashboardPage />
    </ApiHealthProvider>,
  );
}

describe("Dashboard", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/v1/health")) {
          return Promise.resolve(jsonResponse(HEALTHY_PAYLOAD));
        }
        if (url.includes("/api/v1/repos")) {
          return Promise.resolve(jsonResponse({ repositories: [], total: 0 }));
        }
        return Promise.resolve(jsonResponse({ error: { code: "not_found", message: url } }, 404));
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders the dashboard sections", async () => {
    renderDashboard();

    expect(screen.getByRole("heading", { level: 1, name: "Dashboard" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Import a repository" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Recent repositories" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "System status" })).toBeInTheDocument();
    expect(screen.getByText("v1.0 · local-first code intelligence")).toBeInTheDocument();
    expect(screen.getByText("Grounded, consent-gated review")).toBeInTheDocument();
    expect(screen.queryByText("Phase 9")).not.toBeInTheDocument();

    expect(await screen.findByText("No repositories yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /open repository manager/i })).toHaveAttribute(
      "href",
      "/repositories",
    );
  });

  it("shows zero workspace metrics when nothing is imported", async () => {
    renderDashboard();

    expect(await screen.findByText("Registered locally")).toBeInTheDocument();
    expect(screen.getByText("Across all repositories")).toBeInTheDocument();
    expect(screen.getByText("Classes, functions and methods")).toBeInTheDocument();
    expect(screen.getByText("Resolved local imports")).toBeInTheDocument();
  });

  it("shows the backend identity once the health check resolves", async () => {
    renderDashboard();

    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("repo-atlas-api")).toBeInTheDocument();
    expect(screen.getByText("v0.1.0")).toBeInTheDocument();
  });
});
