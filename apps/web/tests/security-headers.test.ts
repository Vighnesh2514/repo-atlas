import nextConfig from "../next.config";
import { afterEach, describe, expect, it, vi } from "vitest";

describe("Next.js security headers", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("limits development WebSocket connections to loopback hosts", async () => {
    vi.stubEnv("NODE_ENV", "development");
    const rules = await nextConfig.headers?.();
    const csp = rules?.[0]?.headers?.find((header) => header.key === "Content-Security-Policy")?.value;

    expect(csp).toContain("ws://127.0.0.1:*");
    expect(csp).toContain("ws://localhost:*");
    expect(csp).toContain("ws://[::1]:*");
    expect(csp).not.toContain(" wss:");
    expect(csp).not.toMatch(/connect-src[^;]*\bws:\s/);
  });

  it("does not grant development WebSocket allowances in production", async () => {
    vi.stubEnv("NODE_ENV", "production");
    const rules = await nextConfig.headers?.();
    const csp = rules?.[0]?.headers?.find((header) => header.key === "Content-Security-Policy")?.value;

    expect(csp).toContain("connect-src 'self'");
    expect(csp).not.toContain("ws://");
    expect(csp).not.toContain("wss:");
  });
});
