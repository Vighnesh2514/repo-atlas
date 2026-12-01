#!/usr/bin/env node
/**
 * Browser E2E orchestrator.
 *
 * Responsibilities:
 *  1. resolve the project Python virtual environment;
 *  2. create an isolated temporary E2E root;
 *  3. select dedicated loopback ports (never 3000/8000);
 *  4. force the E2E environment and the isolated Next.js build directory;
 *  5. build Next.js against the dedicated E2E API origin;
 *  6. verify the generated rewrite manifest;
 *  7. start the API and web servers and wait for readiness;
 *  8. run Playwright;
 *  9. stop both servers reliably (including child trees on Windows);
 * 10. clean temporary data after the servers have stopped.
 *
 * Every failure is fatal: build, manifest, readiness and cleanup failures all
 * produce a non-zero exit code.
 */
import { spawn, spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { createWriteStream, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const webDir = path.join(root, "apps", "web");
const apiDir = path.join(root, "apps", "api");
const nextBin = path.join(root, "node_modules", "next", "dist", "bin", "next");
const playwrightCli = path.join(root, "node_modules", "@playwright", "test", "cli.js");
const distDirName = ".next-e2e";
const distDir = path.join(webDir, distDirName);
const KEEP_DATA = process.env.E2E_KEEP_DATA === "1";
const FORBIDDEN_PORTS = new Set([3000, 8000]);
const AI_MODE = process.argv.includes("--ai");
const AI_STUB_SCRIPT = path.join(root, "e2e", "fixtures", "ai-stub.mjs");
const AI_SPECS = [
  "e2e/specs/ai-stub.spec.ts",
  "e2e/specs/ai-grounding.spec.ts",
  "e2e/specs/ai-review-report.spec.ts",
];

/** Set from the SIGINT/SIGTERM handler. */
let signalReceived = null;
let signalCode = 0;

/** Active child processes, tracked for cancellation and final cleanup. */
let temporaryRoot = null;
let aiStubProcess = null;
let apiProcess = null;
let webProcess = null;
let playwrightProcess = null;
const logStreams = new Set();
const stopPromises = new Map();

class CancelledError extends Error {
  constructor() {
    super("E2E run cancelled by a termination signal.");
    this.name = "CancelledError";
  }
}

function signalExitCode(signal) {
  return signal === "SIGINT" ? 130 : 143;
}

function log(message) {
  console.log(`[e2e] ${message}`);
}

function fail(message) {
  throw new Error(message);
}

function checkCancelled() {
  if (signalReceived) {
    throw new CancelledError();
  }
}

function assertFile(file, description) {
  if (!existsSync(file)) {
    fail(`${description} was not found at ${file}.`);
  }
}

function parsePort(name) {
  const raw = process.env[name];
  if (!raw) {
    return null;
  }
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 1024 || value > 65535) {
    fail(`${name} must be an integer between 1024 and 65535, got ${raw}.`);
  }
  return value;
}

function readTestDelay(name) {
  const raw = process.env[name];
  if (!raw) {
    return 0;
  }
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0) {
    fail(`${name} must be a non-negative number of milliseconds, got ${raw}.`);
  }
  return value;
}

function findFreePort() {
  return new Promise((resolve, reject) => {
    const server = createServer();
    server.unref();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      const selected = typeof address === "object" && address ? address.port : 0;
      server.close((error) => (error ? reject(error) : resolve(selected)));
    });
  });
}

async function selectPorts() {
  const apiPort = parsePort("E2E_API_PORT") ?? (await findFreePort());
  let webPort = parsePort("E2E_WEB_PORT") ?? (await findFreePort());

  if (FORBIDDEN_PORTS.has(apiPort) || FORBIDDEN_PORTS.has(webPort)) {
    fail("E2E ports must not be 3000 or 8000. Set E2E_API_PORT / E2E_WEB_PORT.");
  }
  while (webPort === apiPort) {
    webPort = await findFreePort();
  }
  if (FORBIDDEN_PORTS.has(webPort)) {
    fail("The selected web port is reserved. Set E2E_WEB_PORT explicitly.");
  }
  return { apiPort, webPort };
}

async function selectAuxPort(excluded) {
  let port = await findFreePort();
  while (FORBIDDEN_PORTS.has(port) || excluded.has(port)) {
    port = await findFreePort();
  }
  return port;
}

function resolvePython() {
  if (process.env.E2E_PYTHON) {
    assertFile(process.env.E2E_PYTHON, "E2E_PYTHON");
    return process.env.E2E_PYTHON;
  }
  const candidate =
    process.platform === "win32"
      ? path.join(root, ".venv", "Scripts", "python.exe")
      : path.join(root, ".venv", "bin", "python");
  assertFile(candidate, "Python virtual environment executable");
  return candidate;
}

/**
 * Remove every application/Git setting that could alter the E2E run, while
 * preserving the OS/tooling variables required to launch Node, Python and the
 * app on Windows (PATH, SystemRoot, TEMP/TMP, USERPROFILE/HOME, APPDATA,
 * LOCALAPPDATA, ComSpec, PATHEXT, WINDIR, ProgramFiles, ProgramData,
 * NUMBER_OF_PROCESSORS, PROCESSOR_ARCHITECTURE, USERNAME, etc.).
 *
 * The E2E_* variables and the test-only E2E_TEST_* hooks are preserved and
 * then explicitly overridden below. No REPO_ATLAS_* or GIT_* value from the
 * developer shell reaches a child process.
 */
function sanitizeChildEnvironment(source = process.env) {
  const sanitized = {};
  for (const [key, value] of Object.entries(source)) {
    const upper = key.toUpperCase();
    if (upper.startsWith("REPO_ATLAS_") || upper.startsWith("GIT_")) {
      continue;
    }
    sanitized[key] = value;
  }
  return sanitized;
}

function verifyTooling(python) {
  assertFile(nextBin, "Next.js CLI");
  assertFile(playwrightCli, "Playwright CLI");
  if (AI_MODE) {
    assertFile(AI_STUB_SCRIPT, "AI E2E stub");
  }

  const pythonCheck = spawnSync(python, ["-c", "import fastapi, uvicorn"], {
    cwd: apiDir,
    encoding: "utf8",
    env: sanitizeChildEnvironment(),
  });
  if (pythonCheck.status !== 0) {
    fail(
      `The virtual environment is missing FastAPI/Uvicorn. Run: pip install -r apps/api/requirements-dev.txt\n` +
        `${pythonCheck.stderr ?? ""}`,
    );
  }

  const gitCheck = spawnSync("git", ["--version"], {
    encoding: "utf8",
    env: sanitizeChildEnvironment(),
  });
  if (gitCheck.status !== 0) {
    fail("Git is not available on PATH; the E2E fixture requires Git.");
  }
}

function buildEnvironment({
  e2eRoot,
  dataDir,
  reposDir,
  apiPort,
  webPort,
  python,
  aiStubPort,
}) {
  const aiSettings = AI_MODE
    ? {
        REPO_ATLAS_AI_PROVIDER: "openai_compatible",
        REPO_ATLAS_AI_MODEL: "e2e-stub",
        REPO_ATLAS_AI_BASE_URL: `http://127.0.0.1:${aiStubPort}/v1`,
        REPO_ATLAS_AI_API_KEY: "",
        REPO_ATLAS_AI_TIMEOUT_SECONDS: "5",
        REPO_ATLAS_AI_MAX_CONTEXT_TOKENS: "8000",
        REPO_ATLAS_AI_MAX_OUTPUT_TOKENS: "1000",
        REPO_ATLAS_AI_TEMPERATURE: "0",
        REPO_ATLAS_AI_MAX_RETRIES: "0",
      }
    : {
        REPO_ATLAS_AI_PROVIDER: "mock",
        REPO_ATLAS_AI_MODEL: "e2e-mock",
        REPO_ATLAS_AI_BASE_URL: "",
        REPO_ATLAS_AI_API_KEY: "",
        REPO_ATLAS_AI_TIMEOUT_SECONDS: "30",
        REPO_ATLAS_AI_MAX_CONTEXT_TOKENS: "6000",
        REPO_ATLAS_AI_MAX_OUTPUT_TOKENS: "800",
        REPO_ATLAS_AI_TEMPERATURE: "0.1",
        REPO_ATLAS_AI_MAX_RETRIES: "1",
      };

  return {
    ...sanitizeChildEnvironment(),
    // Backend contract. Explicit values win over apps/api/.env (dotenv override=False).
    REPO_ATLAS_ENV: "test",
    REPO_ATLAS_ALLOWED_ORIGINS: `http://127.0.0.1:${webPort}`,
    REPO_ATLAS_LOG_LEVEL: "WARNING",
    REPO_ATLAS_LOG_JSON: "false",
    REPO_ATLAS_DATA_DIR: dataDir,
    REPO_ATLAS_AI_ENABLED: "true",
    ...aiSettings,
    // Pin the documented defaults so apps/api/.env cannot change scan,
    // graph or Git behaviour underneath the E2E fixtures.
    REPO_ATLAS_MAX_FILE_BYTES: "1048576",
    REPO_ATLAS_MAX_FILES: "50000",
    REPO_ATLAS_MAX_DEPTH: "32",
    REPO_ATLAS_EXCLUDE_DIRS: "",
    REPO_ATLAS_GRAPH_MAX_NODES: "150",
    REPO_ATLAS_GRAPH_MAX_EDGES: "300",
    REPO_ATLAS_GRAPH_NEIGHBORHOOD_NODES: "50",
    REPO_ATLAS_GRAPH_NEIGHBORHOOD_EDGES: "100",
    REPO_ATLAS_GIT_EXECUTABLE: "git",
    REPO_ATLAS_GIT_TIMEOUT_SECONDS: "10",
    REPO_ATLAS_GIT_MAX_OUTPUT_BYTES: "1048576",
    REPO_ATLAS_GIT_MAX_DIFF_BYTES: "512000",
    REPO_ATLAS_GIT_MAX_FILES: "200",
    REPO_ATLAS_GIT_MAX_COMMITS: "50",
    // Web / Next contract.
    BACKEND_API_URL: `http://127.0.0.1:${apiPort}`,
    NEXT_DIST_DIR: distDirName,
    NEXT_TELEMETRY_DISABLED: "1",
    // Test-runner contract. The AI control token is added only to the
    // Playwright and stub child environments, never to the API/web processes.
    E2E_ROOT: e2eRoot,
    E2E_REPOS_DIR: reposDir,
    E2E_WEB_PORT: String(webPort),
    E2E_API_PORT: String(apiPort),
    E2E_PYTHON: python,
    E2E_KEEP_DATA: KEEP_DATA ? "1" : "0",
    E2E_AI_MODE: AI_MODE ? "1" : "0",
    E2E_AI_STUB_URL: AI_MODE ? `http://127.0.0.1:${aiStubPort}` : "",
    E2E_AI_STUB_TOKEN: "",
  };
}

function prepareDistDir() {
  if (existsSync(distDir)) {
    try {
      rmSync(distDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 250 });
    } catch (error) {
      fail(`Could not remove the previous E2E build directory ${distDir}: ${error.message}`);
    }
  }
}

function buildWeb(env) {
  log(`Building Next.js into apps/web/${distDirName} for ${env.BACKEND_API_URL}`);
  prepareDistDir();
  checkCancelled();
  const result = spawnSync(process.execPath, [nextBin, "build"], {
    cwd: webDir,
    env,
    stdio: "inherit",
  });
  checkCancelled();
  if (result.error) {
    fail(`Next.js build could not start: ${result.error.message}`);
  }
  if (result.signal) {
    fail(`Next.js build was terminated by ${result.signal}.`);
  }
  if (result.status !== 0) {
    fail(`Next.js build failed with exit code ${result.status}.`);
  }
}

function verifyBuildManifest(apiPort) {
  const manifestPath = path.join(distDir, "routes-manifest.json");
  assertFile(manifestPath, "E2E Next.js routes manifest");

  let manifest;
  try {
    manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
  } catch (error) {
    fail(`Could not parse ${manifestPath}: ${error.message}`);
  }

  const rewrites = manifest.rewrites ?? {};
  const allRewrites = [
    ...(rewrites.beforeFiles ?? []),
    ...(rewrites.afterFiles ?? []),
    ...(rewrites.fallback ?? []),
  ];
  const apiRewrite = allRewrites.find((item) => item?.source === "/api/:path*");
  const expected = `http://127.0.0.1:${apiPort}/api/:path*`;

  if (!apiRewrite) {
    fail(`The E2E build manifest has no /api/:path* rewrite at ${manifestPath}.`);
  }
  if (apiRewrite.destination !== expected) {
    fail(
      `The E2E build manifest points at ${apiRewrite.destination}, expected ${expected}. ` +
        "Refusing to run against a stale or misdirected build.",
    );
  }
  log(`Verified E2E build manifest rewrite -> ${expected}`);
}

function attachLogStream(child, label, stream) {
  const write = (chunk) => {
    if (!stream.destroyed) {
      stream.write(chunk);
    }
    for (const line of chunk.toString().split(/\r?\n/)) {
      if (line) {
        console.log(`[${label}] ${line}`);
      }
    }
  };

  let ended = false;
  const close = () => {
    if (ended) {
      return;
    }
    ended = true;
    logStreams.delete(stream);
    stream.end();
  };

  child.stdout?.on("data", write);
  child.stderr?.on("data", write);
  child.once("error", close);
  child.once("exit", close);
}

function startProcess(command, args, options, label, logFile) {
  let stream;
  try {
    stream = createWriteStream(logFile, { flags: "a" });
  } catch (error) {
    fail(`Could not open the ${label} log file ${logFile}: ${error.message}`);
  }
  logStreams.add(stream);
  stream.on("error", (error) => {
    console.error(`[e2e] ${label} log stream error: ${error.message}`);
  });

  let child;
  try {
    child = spawn(command, args, {
      ...options,
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
    });
  } catch (error) {
    stream.end();
    logStreams.delete(stream);
    fail(`Could not start ${label}: ${error.message}`);
  }
  child.__spawnError = null;
  child.once("error", (error) => {
    child.__spawnError = error;
    console.error(`[e2e] ${label} process error: ${error.message}`);
  });
  attachLogStream(child, label, stream);
  return child;
}

async function waitForHttp(url, child, label, timeoutMs = 120_000, headers = {}) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    checkCancelled();
    if (child.__spawnError) {
      fail(`${label} failed to start: ${child.__spawnError.message}`);
    }
    if (child.exitCode !== null || child.signalCode !== null) {
      fail(
        `${label} exited before becoming ready (code ${child.exitCode}, signal ${child.signalCode}).`,
      );
    }
    try {
      const response = await fetch(url, {
        signal: AbortSignal.timeout(2_000),
        headers,
      });
      if (response.ok) {
        checkCancelled();
        return;
      }
    } catch {
      // Server is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  checkCancelled();
  fail(`${label} did not become ready at ${url} within ${timeoutMs}ms.`);
}

async function cancellableDelay(ms) {
  if (!ms || ms <= 0) {
    checkCancelled();
    return;
  }
  const started = Date.now();
  await new Promise((resolve) => {
    const timer = setInterval(() => {
      if (signalReceived || Date.now() - started >= ms) {
        clearInterval(timer);
        resolve();
      }
    }, 50);
  });
}

/**
 * Test-only hook used by scripts/regression-e2e-signal.mjs to exercise the
 * same handler path as an OS console signal on Windows, where a child process
 * cannot reliably receive a catchable SIGINT from another process.
 */
function maybeEmitTestSignal(label) {
  if (process.env.E2E_TEST_EMIT_SIGNAL_ON !== label) {
    return;
  }
  const signal = process.env.E2E_TEST_EMIT_SIGNAL === "SIGINT" ? "SIGINT" : "SIGTERM";
  setTimeout(() => {
    process.emit(signal);
  }, 100);
}

function stopProcessOnce(child, label) {
  if (!child) {
    return Promise.resolve(true);
  }
  if (!stopPromises.has(child)) {
    stopPromises.set(child, stopProcess(child, label));
  }
  return stopPromises.get(child);
}

async function stopProcess(child, label) {
  if (!child || child.exitCode !== null || child.signalCode !== null) {
    return true;
  }
  if (!child.pid) {
    return true;
  }
  const exited = new Promise((resolve) => child.once("exit", () => resolve(true)));

  try {
    if (process.platform === "win32") {
      const systemRoot = process.env.SystemRoot ?? "C:\\Windows";
      const taskkill = path.join(systemRoot, "System32", "taskkill.exe");
      const result = spawnSync(taskkill, ["/PID", String(child.pid), "/T", "/F"], {
        stdio: "ignore",
      });
      if (result.status !== 0) {
        console.warn(`[e2e] taskkill reported ${result.status} for ${label}; forcing termination.`);
        child.kill();
      }
    } else {
      child.kill("SIGTERM");
    }
  } catch (error) {
    console.warn(`[e2e] Could not signal ${label}: ${error.message}`);
    try {
      child.kill();
    } catch {
      // already gone
    }
  }

  const timedOut = new Promise((resolve) => setTimeout(() => resolve(false), 10_000));
  const stopped = await Promise.race([exited, timedOut]);
  if (!stopped) {
    console.error(`[e2e] ${label} did not exit; sending SIGKILL.`);
    try {
      child.kill("SIGKILL");
    } catch {
      // already gone
    }
    await Promise.race([exited, new Promise((resolve) => setTimeout(resolve, 2_000))]);
    return false;
  }
  return true;
}

async function stopAllChildren() {
  const results = await Promise.allSettled([
    stopProcessOnce(playwrightProcess, "playwright"),
    stopProcessOnce(webProcess, "web"),
    stopProcessOnce(apiProcess, "api"),
    stopProcessOnce(aiStubProcess, "ai-stub"),
  ]);
  return results.every((result) => result.status === "fulfilled" && result.value === true);
}

async function closeLogStreams() {
  const streams = [...logStreams];
  logStreams.clear();
  await Promise.all(
    streams.map(
      (stream) =>
        new Promise((resolve) => {
          if (stream.closed || stream.destroyed) {
            resolve();
            return;
          }
          const timer = setTimeout(() => {
            stream.destroy();
            resolve();
          }, 2_000);
          const done = () => {
            clearTimeout(timer);
            resolve();
          };
          stream.once("close", done);
          stream.once("error", () => {
            stream.destroy();
            done();
          });
          if (!stream.writableEnded) {
            stream.end();
          }
        }),
    ),
  );
}

function removeTemporaryRoot(rootPath) {
  if (!rootPath) {
    return true;
  }
  if (KEEP_DATA) {
    console.log(`[e2e] E2E_KEEP_DATA=1; retained ${rootPath}`);
    return true;
  }
  try {
    rmSync(rootPath, { recursive: true, force: true, maxRetries: 20, retryDelay: 250 });
    return true;
  } catch (error) {
    console.error(`[e2e] Failed to remove temporary E2E root ${rootPath}: ${error.message}`);
    return false;
  }
}

function requestCancellation(signal) {
  if (signalReceived) {
    return;
  }
  signalReceived = signal;
  signalCode = signalExitCode(signal);
  console.error(`[e2e] Received ${signal}; stopping active processes.`);
  void stopAllChildren().catch((error) => {
    console.error(`[e2e] Error while stopping children: ${error.message}`);
  });
}

async function main() {
  if (signalReceived) {
    return signalCode || 1;
  }

  const python = resolvePython();
  verifyTooling(python);
  const { apiPort, webPort } = await selectPorts();

  let aiStubPort = null;
  let aiStubToken = "";
  if (AI_MODE) {
    aiStubPort = await selectAuxPort(new Set([apiPort, webPort]));
    aiStubToken = randomBytes(32).toString("hex");
  }

  let exitCode = 1;

  try {
    temporaryRoot = mkdtempSync(path.join(tmpdir(), "repoatlas-e2e-"));
    const dataDir = path.join(temporaryRoot, "data");
    const reposDir = path.join(temporaryRoot, "repos");
    mkdirSync(dataDir, { recursive: true });
    mkdirSync(reposDir, { recursive: true });

    const env = buildEnvironment({
      e2eRoot: temporaryRoot,
      dataDir,
      reposDir,
      apiPort,
      webPort,
      python,
      aiStubPort,
    });
    const apiLog = path.join(temporaryRoot, "api.log");
    const webLog = path.join(temporaryRoot, "web.log");
    const aiStubLog = path.join(temporaryRoot, "ai-stub.log");
    const webUrl = `http://127.0.0.1:${webPort}`;
    const apiUrl = `http://127.0.0.1:${apiPort}`;
    const aiStubUrl = AI_MODE ? `http://127.0.0.1:${aiStubPort}` : null;

    log(`Root: ${temporaryRoot}`);
    log(`API:  ${apiUrl}`);
    log(`Web:  ${webUrl}`);
    if (aiStubUrl) {
      log(`AI:   ${aiStubUrl}`);
    }
    log(`Data: ${dataDir}`);
    log(`Build: ${distDir}`);

    checkCancelled();
    buildWeb(env);
    checkCancelled();
    verifyBuildManifest(apiPort);
    checkCancelled();

    if (AI_MODE) {
      const stubEnv = {
        ...env,
        E2E_AI_STUB_PORT: String(aiStubPort),
        E2E_AI_STUB_TOKEN: aiStubToken,
        E2E_AI_STUB_MODEL: "e2e-stub",
      };
      aiStubProcess = startProcess(
        process.execPath,
        [AI_STUB_SCRIPT],
        { cwd: root, env: stubEnv },
        "ai-stub",
        aiStubLog,
      );
      log("AI stub started; awaiting readiness.");
      await waitForHttp(
        `${aiStubUrl}/__e2e/health`,
        aiStubProcess,
        "AI stub",
        30_000,
        { "x-e2e-token": aiStubToken },
      );
      log(`Verified AI stub at ${aiStubUrl} (loopback only, token-gated).`);
      checkCancelled();
    }

    apiProcess = startProcess(
      python,
      ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(apiPort)],
      { cwd: apiDir, env },
      "api",
      apiLog,
    );
    log("API process started; awaiting readiness.");
    maybeEmitTestSignal("api");
    await cancellableDelay(readTestDelay("E2E_TEST_API_STARTUP_DELAY_MS"));
    checkCancelled();
    await waitForHttp(`${apiUrl}/api/v1/health`, apiProcess, "API", 120_000);
    checkCancelled();

    webProcess = startProcess(
      process.execPath,
      [nextBin, "start", "-H", "127.0.0.1", "-p", String(webPort)],
      { cwd: webDir, env },
      "web",
      webLog,
    );
    log("Web process started; awaiting readiness.");
    maybeEmitTestSignal("web");
    await cancellableDelay(readTestDelay("E2E_TEST_WEB_STARTUP_DELAY_MS"));
    checkCancelled();
    await waitForHttp(`${webUrl}/settings`, webProcess, "Web", 120_000);
    checkCancelled();

    const proxied = await fetch(`${webUrl}/api/v1/health`, {
      signal: AbortSignal.timeout(5_000),
    });
    checkCancelled();
    if (!proxied.ok) {
      fail(`The web proxy did not reach the E2E API (HTTP ${proxied.status}).`);
    }
    const health = await proxied.json();
    if (health?.service !== "repo-atlas-api") {
      fail(`The web proxy reached an unexpected backend: ${JSON.stringify(health)}`);
    }
    log("Verified web -> Next rewrite -> E2E API health path.");
    checkCancelled();

    if (AI_MODE) {
      const webControlProbe = await fetch(`${webUrl}/__e2e/health`, {
        signal: AbortSignal.timeout(5_000),
      });
      const webControlBody = await webControlProbe.text().catch(() => "");
      if (webControlBody.includes("repoatlas-ai-stub")) {
        fail("The AI stub control endpoint is reachable through the Next.js web server.");
      }

      const stubControlProbe = await fetch(`${aiStubUrl}/__e2e/state`, {
        signal: AbortSignal.timeout(5_000),
      });
      if (stubControlProbe.status !== 401) {
        fail(
          `The AI stub control endpoint did not require its token (HTTP ${stubControlProbe.status}).`,
        );
      }
      log("Verified the AI stub control endpoint is loopback-only, token-gated and not proxied.");

      const stateResponse = await fetch(`${aiStubUrl}/__e2e/state`, {
        headers: { "x-e2e-token": aiStubToken },
        signal: AbortSignal.timeout(5_000),
      });
      checkCancelled();
      if (!stateResponse.ok) {
        fail(`The AI stub control endpoint failed with HTTP ${stateResponse.status}.`);
      }
      const state = await stateResponse.json();
      if (state?.calls !== 0) {
        fail(`The AI stub received ${state?.calls} provider call(s) before Playwright started.`);
      }
      log("Verified the AI stub has not been called before the browser tests.");
      checkCancelled();
    }

    const userArgs = process.argv.slice(2).filter((arg) => arg !== "--ai");
    const hasSpecArg = userArgs.some((arg) => arg.endsWith(".spec.ts"));
    const playwrightArgs =
      AI_MODE && !hasSpecArg ? [...userArgs, ...AI_SPECS] : userArgs;
    const playwrightEnv =
      AI_MODE && aiStubUrl
        ? { ...env, E2E_AI_STUB_URL: aiStubUrl, E2E_AI_STUB_TOKEN: aiStubToken }
        : env;

    checkCancelled();
    const playwright = spawn(process.execPath, [playwrightCli, "test", ...playwrightArgs], {
      cwd: root,
      env: playwrightEnv,
      stdio: "inherit",
      windowsHide: false,
    });
    playwrightProcess = playwright;
    const outcome = await new Promise((resolve, reject) => {
      playwright.once("error", reject);
      playwright.once("exit", (code, signal) => resolve({ code, signal }));
    });
    playwrightProcess = null;

    if (signalReceived) {
      exitCode = signalCode || 130;
    } else if (outcome.signal) {
      fail(`Playwright was terminated by ${outcome.signal}.`);
    } else {
      exitCode = outcome.code ?? 1;
    }
  } catch (error) {
    if (error instanceof CancelledError) {
      exitCode = signalCode || 130;
    } else {
      throw error;
    }
  } finally {
    const childrenStopped = await stopAllChildren();
    await closeLogStreams();
    const cleanupOk = removeTemporaryRoot(temporaryRoot);
    if (!childrenStopped || !cleanupOk) {
      exitCode = 1;
    } else if (signalReceived && exitCode === 1) {
      exitCode = signalCode || 130;
    }
  }

  return exitCode;
}

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => requestCancellation(signal));
}

main()
  .then((code) => {
    process.exit(code);
  })
  .catch((error) => {
    console.error(`\n[e2e] ${error instanceof Error ? error.message : String(error)}\n`);
    process.exit(signalReceived ? signalCode || 1 : 1);
  });
