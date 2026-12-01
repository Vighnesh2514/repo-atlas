import { existsSync } from "node:fs";
import path from "node:path";

import { test, expect } from "../fixtures/test";
import { e2eEnv, isLoopbackHost } from "../fixtures/env";
import {
  getTree,
  listRepositories,
  readError,
  type TreeEntry,
} from "../support/api";

test.describe("security and isolation", () => {
  test("sets browser security headers and keeps the same-origin API workflow", async ({ page }) => {
    const pageResponse = await page.goto("/");
    expect(pageResponse).not.toBeNull();
    const pageHeaders = pageResponse!.headers();
    expect(pageHeaders["content-security-policy"]).toContain("default-src 'self'");
    expect(pageHeaders["content-security-policy"]).toContain("frame-ancestors 'none'");
    expect(pageHeaders["x-content-type-options"]).toBe("nosniff");
    expect(pageHeaders["x-frame-options"]).toBe("DENY");
    expect(pageHeaders["referrer-policy"]).toBe("no-referrer");

    const apiResult = await page.evaluate(async () => {
      const response = await fetch("/api/v1/health");
      return {
        status: response.status,
        contentSecurityPolicy: response.headers.get("content-security-policy"),
        contentTypeOptions: response.headers.get("x-content-type-options"),
      };
    });
    expect(apiResult.status).toBe(200);
    expect(apiResult.contentSecurityPolicy).toContain("frame-ancestors 'none'");
    expect(apiResult.contentTypeOptions).toBe("nosniff");
  });

  test("rejects path traversal and absolute read paths", async ({ api, repoFactory }) => {
    const { repository } = await repoFactory.create();

    const traversal = await api.get(`/api/v1/repos/${repository.id}/file`, {
      params: { path: "../outside.txt" },
    });
    expect(traversal.status()).toBe(400);
    expect((await readError(traversal)).error?.code).toBe("path_traversal");

    const absolute = await api.get(`/api/v1/repos/${repository.id}/file`, {
      params: { path: "C:\\Windows\\win.ini" },
    });
    expect(absolute.status()).toBe(400);
    expect((await readError(absolute)).error?.code).toBe("invalid_path");
  });

  test("excludes credential files and refuses secret-looking source reads", async ({
    api,
    repoFactory,
  }) => {
    const { repository } = await repoFactory.create();
    const rootEntries = await getTree(api, repository.id);
    const rootNames = new Set(rootEntries.map((entry: TreeEntry) => entry.name.toLowerCase()));
    expect(rootNames.has(".env")).toBe(false);
    expect(rootNames.has("id_rsa")).toBe(false);

    const sourceEntries = await getTree(api, repository.id, "src");
    expect(sourceEntries.some((entry) => entry.name === "leaked_value.py")).toBe(true);

    for (const secretName of [".env", "id_rsa"]) {
      const response = await api.get(`/api/v1/repos/${repository.id}/file`, {
        params: { path: secretName },
      });
      expect(response.status()).toBe(404);
      expect((await readError(response)).error?.code).toBe("file_not_found");
    }

    const secretRead = await api.get(`/api/v1/repos/${repository.id}/file`, {
      params: { path: "src/leaked_value.py" },
    });
    expect(secretRead.status()).toBe(403);
    expect((await readError(secretRead)).error?.code).toBe("sensitive_file");
  });

  test("uses the isolated database and mock AI provider", async ({ api, repoFactory }) => {
    const { repository } = await repoFactory.create();

    expect(path.resolve(e2eEnv.dataDir)).not.toBe(path.resolve(process.cwd(), "data"));
    expect(path.relative(e2eEnv.root, e2eEnv.dataDir).startsWith("..")).toBe(false);
    expect(existsSync(path.join(e2eEnv.dataDir, "atlas.db"))).toBe(true);

    const repositories = await listRepositories(api);
    expect(repositories.some((item) => item.id === repository.id)).toBe(true);

    const aiStatus = await api.get(`/api/v1/repos/${repository.id}/ai/status`);
    expect(aiStatus.status()).toBe(200);
    const ai = (await aiStatus.json()) as {
      provider: string;
      local: boolean;
      enabled: boolean;
      configured: boolean;
    };
    expect(ai.provider).toBe("mock");
    expect(ai.local).toBe(true);
    expect(ai.enabled).toBe(true);
    expect(ai.configured).toBe(true);
  });

  test("keeps browser traffic on loopback", async ({ page, repoFactory }) => {
    const { repository } = await repoFactory.create();
    await page.goto("/");
    await page.goto("/settings");
    await page.goto(`/explorer?repo=${repository.id}`);
    await page.goto(`/changes?repo=${repository.id}`);

    const resources = await page.evaluate(() =>
      performance.getEntriesByType("resource").map((entry) => entry.name),
    );
    const external = resources.filter((url) => {
      try {
        const parsed = new URL(url);
        return ["http:", "https:", "ws:", "wss:"].includes(parsed.protocol)
          ? !isLoopbackHost(parsed.hostname)
          : false;
      } catch {
        return false;
      }
    });
    expect(external).toEqual([]);
  });
});
