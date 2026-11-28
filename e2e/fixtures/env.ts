import { existsSync } from "node:fs";
import path from "node:path";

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

const root = path.resolve(required("E2E_ROOT"));
const dataDir = path.resolve(required("REPO_ATLAS_DATA_DIR"));
const reposDir = path.resolve(required("E2E_REPOS_DIR"));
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
if (process.env.REPO_ATLAS_AI_PROVIDER !== "mock") {
  throw new Error("REPO_ATLAS_AI_PROVIDER must be mock for browser E2E.");
}
if (process.env.REPO_ATLAS_AI_MODEL !== "e2e-mock") {
  throw new Error("REPO_ATLAS_AI_MODEL must be e2e-mock for browser E2E.");
}
if ((process.env.REPO_ATLAS_AI_BASE_URL ?? "") !== "" || (process.env.REPO_ATLAS_AI_API_KEY ?? "") !== "") {
  throw new Error("REPO_ATLAS_AI_BASE_URL and REPO_ATLAS_AI_API_KEY must be empty for browser E2E.");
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
} as const;

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

export function isLoopbackHost(hostname: string): boolean {
  return LOOPBACK_HOSTS.has(hostname.toLowerCase());
}
