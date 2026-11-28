import { randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, rmSync } from "node:fs";
import path from "node:path";

import { e2eEnv } from "./fixtures/env";
import { getAIStubState, resetAIStub } from "./support/ai";

function verifyManifest(): void {
  const manifestPath = path.join(e2eEnv.distDir, "routes-manifest.json");
  const manifest = JSON.parse(readFileSync(manifestPath, "utf8")) as {
    rewrites?: {
      beforeFiles?: Array<{ source?: string; destination?: string }>;
      afterFiles?: Array<{ source?: string; destination?: string }>;
      fallback?: Array<{ source?: string; destination?: string }>;
    };
  };
  const rewrites = manifest.rewrites ?? {};
  const all = [
    ...(rewrites.beforeFiles ?? []),
    ...(rewrites.afterFiles ?? []),
    ...(rewrites.fallback ?? []),
  ];
  const apiRewrite = all.find((item) => item.source === "/api/:path*");
  const expected = `http://127.0.0.1:${e2eEnv.apiPort}/api/:path*`;
  if (apiRewrite?.destination !== expected) {
    throw new Error(
      `Refusing to run: the E2E build rewrite is ${apiRewrite?.destination ?? "missing"}, expected ${expected}.`,
    );
  }
}

async function verifyProxyIsolation(): Promise<void> {
  const sentinelName = `repoatlas-proxy-sentinel-${randomUUID().slice(0, 8)}`;
  const sentinelDir = path.join(e2eEnv.root, sentinelName);
  mkdirSync(sentinelDir, { recursive: true });

  let sentinelId: number | null = null;
  let primaryError: unknown = null;

  try {
    const register = await fetch(`${e2eEnv.apiUrl}/api/v1/repos`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ path: sentinelDir }),
      signal: AbortSignal.timeout(10_000),
    });
    if (!register.ok) {
      throw new Error(
        `Direct E2E API sentinel registration failed with HTTP ${register.status}: ` +
          `${await register.text()}`,
      );
    }
    const sentinel = (await register.json()) as { id?: number; name?: string };
    if (!Number.isInteger(sentinel.id)) {
      throw new Error(`The direct E2E API returned an invalid sentinel payload.`);
    }
    sentinelId = sentinel.id as number;

    const aiStatusResponse = await fetch(
      `${e2eEnv.apiUrl}/api/v1/repos/${sentinelId}/ai/status`,
      { signal: AbortSignal.timeout(10_000) },
    );
    if (!aiStatusResponse.ok) {
      throw new Error(
        `Direct E2E API AI status failed with HTTP ${aiStatusResponse.status}: ` +
          `${await aiStatusResponse.text()}`,
      );
    }
    const aiStatus = (await aiStatusResponse.json()) as {
      provider?: string;
      model?: string | null;
      local?: boolean;
      configured?: boolean;
      config_error?: string | null;
    };
    if (e2eEnv.aiMode) {
      if (
        aiStatus.provider !== "openai_compatible" ||
        aiStatus.model !== "e2e-stub" ||
        aiStatus.local !== true ||
        aiStatus.configured !== true ||
        aiStatus.config_error !== null
      ) {
        throw new Error(
          `The backend is not using the isolated AI stub: ${JSON.stringify(aiStatus)}`,
        );
      }
    } else if (
      aiStatus.provider !== "mock" ||
      aiStatus.model !== "e2e-mock" ||
      aiStatus.configured !== true
    ) {
      throw new Error(
        `The backend is not using the B1 mock provider: ${JSON.stringify(aiStatus)}`,
      );
    }

    const proxyResponse = await fetch(`${e2eEnv.webUrl}/api/v1/repos`, {
      signal: AbortSignal.timeout(10_000),
    });
    if (!proxyResponse.ok) {
      throw new Error(
        `The Next.js API proxy failed with HTTP ${proxyResponse.status} during sentinel verification.`,
      );
    }
    const proxyBody = (await proxyResponse.json()) as {
      repositories?: Array<{ id?: number; name?: string }>;
    };
    const found = proxyBody.repositories?.some(
      (repository) => repository.id === sentinelId && repository.name === sentinelName,
    );
    if (!found) {
      throw new Error(
        `The Next.js proxy did not return the isolated sentinel repository ${sentinelName} ` +
          "(the running proxy may not reach the E2E API/database).",
      );
    }
    console.log(`[e2e] Verified isolated proxy sentinel ${sentinelName}.`);
  } catch (error) {
    primaryError = error;
  } finally {
    if (sentinelId !== null) {
      try {
        const deletion = await fetch(`${e2eEnv.apiUrl}/api/v1/repos/${sentinelId}`, {
          method: "DELETE",
          signal: AbortSignal.timeout(10_000),
        });
        if (![204, 404].includes(deletion.status)) {
          throw new Error(
            `Sentinel cleanup DELETE returned HTTP ${deletion.status}: ${await deletion.text()}`,
          );
        }
      } catch (error) {
        if (primaryError === null) {
          primaryError = error;
        } else {
          console.error(`[e2e] Sentinel cleanup failed: ${String(error)}`);
        }
      }
    }

    try {
      rmSync(sentinelDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
    } catch (error) {
      if (primaryError === null) {
        primaryError = error;
      } else {
        console.error(`[e2e] Sentinel directory cleanup failed: ${String(error)}`);
      }
    }
  }

  if (primaryError !== null) {
    throw primaryError;
  }
}

export default async function globalSetup(): Promise<void> {
  verifyManifest();

  const healthResponse = await fetch(`${e2eEnv.apiUrl}/api/v1/health`, {
    signal: AbortSignal.timeout(10_000),
  });
  if (!healthResponse.ok) {
    throw new Error(`The E2E API health check failed with HTTP ${healthResponse.status}.`);
  }
  const health = (await healthResponse.json()) as { status?: string; service?: string };
  if (health.status !== "ok" || health.service !== "repo-atlas-api") {
    throw new Error(`Unexpected E2E API health payload: ${JSON.stringify(health)}`);
  }

  await verifyProxyIsolation();

  if (e2eEnv.aiMode) {
    const state = await getAIStubState();
    if (state.calls !== 0) {
      throw new Error(
        `The isolated AI stub recorded ${state.calls} provider call(s) before the tests started.`,
      );
    }
    await resetAIStub();
    console.log("[e2e] Verified the isolated AI stub with zero provider calls.");
  }

  const proxyResponse = await fetch(`${e2eEnv.webUrl}/api/v1/repos`, {
    signal: AbortSignal.timeout(10_000),
  });
  if (!proxyResponse.ok) {
    throw new Error(`The Next.js API proxy failed with HTTP ${proxyResponse.status}.`);
  }
  const repositories = (await proxyResponse.json()) as { total?: number };

  console.log(
    `[e2e] Ready: API ${e2eEnv.apiUrl}, web ${e2eEnv.webUrl}, ` +
      `${repositories.total ?? 0} repositories in the isolated database.`,
  );
}
