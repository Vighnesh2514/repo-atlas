import { existsSync, realpathSync } from "node:fs";
import path from "node:path";

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

export function isLoopbackHost(hostname: string): boolean {
  return LOOPBACK_HOSTS.has(hostname.toLowerCase());
}

function required(name: string): string {
  const value = process.env[name];
  if (!value) {
    throw new Error(
      `Missing ${name}. Run the browser E2E suite through "npm run test:e2e" (or "npm run test:e2e:ui").`,
    );
  }
  return value;
}

function requiredPort(name: string): number {
  const raw = required(name);
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 1024 || value > 65535) {
    throw new Error(`${name} must be a port between 1024 and 65535, got ${raw}.`);
  }
  return value;
}

function assertInsideRoot(root: string, candidate: string, name: string): void {
  const relative = path.relative(root, candidate);
  if (!relative || relative.startsWith("..") || path.isAbsolute(relative)) {
    throw new Error(`${name} must be inside the temporary E2E root (${root}), got ${candidate}.`);
  }
}

function canonicalPath(value: string): string {
  const resolved = path.resolve(value);
  if (!existsSync(resolved)) {
    return resolved;
  }
  // Node can inherit an 8.3 short path (for example RUNNER~1) while Python's
  // Path.resolve() and Git report the long canonical path. Normalize once so
  // comparisons between fixture paths, the API and Git agree on every runner.
  return realpathSync.native(resolved);
}

const root = canonicalPath(required("E2E_ROOT"));
const dataDir = canonicalPath(required("REPO_ATLAS_DATA_DIR"));
const reposDir = canonicalPath(required("E2E_REPOS_DIR"));
const python = required("E2E_PYTHON");
const webPort = requiredPort("E2E_WEB_PORT");
const apiPort = requiredPort("E2E_API_PORT");
const distDir = path.resolve(process.cwd(), "apps", "web", ".next-e2e");

assertInsideRoot(root, dataDir, "REPO_ATLAS_DATA_DIR");
assertInsideRoot(root, reposDir, "E2E_REPOS_DIR");

if (!existsSync(python)) {
  throw new Error(`The E2E Python executable does not exist: ${python}.`);
}
if (webPort === apiPort) {
  throw new Error("E2E_WEB_PORT and E2E_API_PORT must be different.");
}
if ([3000, 8000].includes(webPort) || [3000, 8000].includes(apiPort)) {
  throw new Error("Browser E2E must not use the development ports 3000 or 8000.");
}
if (path.resolve(dataDir) === path.resolve(process.cwd(), "data")) {
  throw new Error("Refusing to use the real RepoAtlas data directory for browser E2E.");
}
if (process.env.NEXT_DIST_DIR !== ".next-e2e") {
  throw new Error("NEXT_DIST_DIR must be .next-e2e for browser E2E.");
}
if (process.env.REPO_ATLAS_ENV !== "test") {
  throw new Error("REPO_ATLAS_ENV must be test for browser E2E.");
}
if (process.env.REPO_ATLAS_AI_ENABLED !== "true") {
  throw new Error("REPO_ATLAS_AI_ENABLED must be true for browser E2E.");
}

const aiMode = process.env.E2E_AI_MODE === "1";
const aiStubUrl = process.env.E2E_AI_STUB_URL ?? "";
const aiStubToken = process.env.E2E_AI_STUB_TOKEN ?? "";

function assertPinnedEnvironment(
  expected: Record<string, string>,
  mode: string,
): void {
  for (const [name, value] of Object.entries(expected)) {
    if ((process.env[name] ?? "") !== value) {
      throw new Error(`${name} must be ${JSON.stringify(value)} in ${mode} browser E2E.`);
    }
  }
}

if (aiMode) {
  if (process.env.REPO_ATLAS_AI_PROVIDER !== "openai_compatible") {
    throw new Error("REPO_ATLAS_AI_PROVIDER must be openai_compatible in AI E2E mode.");
  }
  if (process.env.REPO_ATLAS_AI_MODEL !== "e2e-stub") {
    throw new Error("REPO_ATLAS_AI_MODEL must be e2e-stub in AI E2E mode.");
  }
  let stub: URL;
  try {
    stub = new URL(aiStubUrl);
  } catch {
    throw new Error("E2E_AI_STUB_URL must be a valid loopback URL in AI E2E mode.");
  }
  if (!isLoopbackHost(stub.hostname) || stub.protocol !== "http:") {
    throw new Error("The AI stub URL must use http on a loopback host.");
  }
  if ((process.env.REPO_ATLAS_AI_BASE_URL ?? "") !== `${aiStubUrl}/v1`) {
    throw new Error("REPO_ATLAS_AI_BASE_URL must point at the isolated AI stub.");
  }
  if ((process.env.REPO_ATLAS_AI_API_KEY ?? "") !== "") {
    throw new Error("REPO_ATLAS_AI_API_KEY must be empty for loopback AI E2E.");
  }
  if (aiStubToken.length < 16) {
    throw new Error("E2E_AI_STUB_TOKEN must be present in AI E2E mode.");
  }
  assertPinnedEnvironment(
    {
      REPO_ATLAS_AI_TIMEOUT_SECONDS: "5",
      REPO_ATLAS_AI_MAX_CONTEXT_TOKENS: "8000",
      REPO_ATLAS_AI_MAX_OUTPUT_TOKENS: "1000",
      REPO_ATLAS_AI_TEMPERATURE: "0",
      REPO_ATLAS_AI_MAX_RETRIES: "0",
    },
    "AI",
  );
} else {
  if (process.env.REPO_ATLAS_AI_PROVIDER !== "mock") {
    throw new Error("REPO_ATLAS_AI_PROVIDER must be mock for browser E2E.");
  }
  if (process.env.REPO_ATLAS_AI_MODEL !== "e2e-mock") {
    throw new Error("REPO_ATLAS_AI_MODEL must be e2e-mock for browser E2E.");
  }
  if (
    (process.env.REPO_ATLAS_AI_BASE_URL ?? "") !== "" ||
    (process.env.REPO_ATLAS_AI_API_KEY ?? "") !== ""
  ) {
    throw new Error(
      "REPO_ATLAS_AI_BASE_URL and REPO_ATLAS_AI_API_KEY must be empty for browser E2E.",
    );
  }
  if (aiStubUrl !== "" || aiStubToken !== "") {
    throw new Error("The AI stub must not be configured for the mock browser E2E suite.");
  }
  assertPinnedEnvironment(
    {
      REPO_ATLAS_AI_TIMEOUT_SECONDS: "30",
      REPO_ATLAS_AI_MAX_CONTEXT_TOKENS: "6000",
      REPO_ATLAS_AI_MAX_OUTPUT_TOKENS: "800",
      REPO_ATLAS_AI_TEMPERATURE: "0.1",
      REPO_ATLAS_AI_MAX_RETRIES: "1",
    },
    "mock",
  );
}

export const e2eEnv = {
  root,
  dataDir,
  reposDir,
  python,
  webPort,
  apiPort,
  webUrl: `http://127.0.0.1:${webPort}`,
  apiUrl: `http://127.0.0.1:${apiPort}`,
  distDir,
  keepData: process.env.E2E_KEEP_DATA === "1",
  aiMode,
  aiStubUrl,
  aiStubToken,
} as const;
