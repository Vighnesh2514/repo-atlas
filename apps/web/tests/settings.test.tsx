import { render, screen } from "@testing-library/react";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SettingsView } from "@/components/settings/settings-view";
import { ApiHealthProvider } from "@/components/system/api-status";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: { href: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

const AI_STATUS = {
  enabled: true,
  configured: true,
  provider: "mock",
  model: "mock-model",
  local: true,
  config_error: null,
  consent_required: false,
  consented: true,
  consent_current: true,
  consented_at: "2026-11-27T10:00:00Z",
  consented_provider: "mock",
  consented_model: "mock-model",
  config_fingerprint: "sha256:" + "a".repeat(64),
  limits: {
    context_tokens: 6000,
    output_tokens: 800,
    timeout_seconds: 30,
    max_retries: 1,
    temperature: 0.1,
  },
};

describe("SettingsView", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows version, backend, AI, privacy and limitations without secrets", async () => {
    installFetch([
      (url) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/health") {
          return jsonResponse({ status: "ok", service: "repo-atlas-api", version: "0.1.0" });
        }
        if (parsed.pathname === "/api/v1/repos") {
          return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        if (parsed.pathname === "/api/v1/repos/1/ai/status") {
          return jsonResponse(AI_STATUS);
        }
        return undefined;
      },
    ]);

    render(
      <ApiHealthProvider>
        <SettingsView />
      </ApiHealthProvider>,
    );

    expect(await screen.findByText(/RepoAtlas API v0\.1\.0/)).toBeInTheDocument();
    expect(await screen.findByText(/mock \/ mock-model/)).toBeInTheDocument();
    expect(screen.getByText("Phase 8.4 · Complete")).toBeInTheDocument();
    expect(screen.getByText(/Repository indexing, parsing and dependency analysis run locally/)).toBeInTheDocument();
    expect(screen.getByText(/AI is disabled by default/)).toBeInTheDocument();
    expect(screen.getByText(/Review reports are short-lived/)).toBeInTheDocument();
    expect(screen.queryByText(/Phase 7/)).not.toBeInTheDocument();
    expect(screen.queryByText(/sk-[A-Za-z0-9]{20}/)).not.toBeInTheDocument();
  });
});
