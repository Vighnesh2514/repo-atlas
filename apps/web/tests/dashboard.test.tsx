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
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(HEALTHY_PAYLOAD)));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders the dashboard sections", () => {
    renderDashboard();

    expect(screen.getByRole("heading", { level: 1, name: "Dashboard" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Import a repository" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Recent repositories" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "System status" })).toBeInTheDocument();
  });

  it("marks unimplemented actions as unavailable", () => {
    renderDashboard();

    expect(screen.getByRole("button", { name: /import repository/i })).toBeDisabled();
    expect(screen.getByText(/not enabled yet/i)).toBeInTheDocument();
    expect(screen.getByText("No repositories yet")).toBeInTheDocument();
    expect(screen.getByText(/available after indexing/i)).toBeInTheDocument();
  });

  it("shows the backend identity once the health check resolves", async () => {
    renderDashboard();

    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("repo-atlas-api")).toBeInTheDocument();
    expect(screen.getByText("v0.1.0")).toBeInTheDocument();
  });
});
