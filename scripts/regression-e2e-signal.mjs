#!/usr/bin/env node
/**
 * Regression check for startup cancellation.
 *
 * Runs the real orchestrator twice and uses the test-only signal hook to
 * invoke the same process.on("SIGINT"/"SIGTERM") handler path during:
 *   - API startup (before the API health check completes)
 *   - web startup (after the API is ready, before the web health check completes)
 *
 * The hook exists because Windows does not reliably deliver a catchable
 * SIGINT/SIGTERM from one Node process to another. Normal E2E runs do not set
 * E2E_TEST_EMIT_SIGNAL_ON and are unaffected.
 */
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { createConnection } from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const orchestrator = path.join(root, "scripts", "e2e.mjs");
const spec = "e2e/specs/settings.spec.ts";

function portIsOpen(port) {
  return new Promise((resolve) => {
    const socket = createConnection({ host: "127.0.0.1", port });
    let settled = false;
    const finish = (open) => {
      if (settled) {
        return;
      }
      settled = true;
      socket.destroy();
      resolve(open);
    };
    socket.setTimeout(1_000);
    socket.once("connect", () => finish(true));
    socket.once("timeout", () => finish(false));
    socket.once("error", () => finish(false));
  });
}

async function waitForPortClosed(port, timeoutMs = 5_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (!(await portIsOpen(port))) {
      return true;
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  return false;
}

function parseEndpoint(output, label) {
  const match = output.match(new RegExp(`\\[e2e\\] ${label}:\\s+http://127\\.0\\.0\\.1:(\\d+)`));
  return match ? Number(match[1]) : null;
}

async function runCase(label) {
  const output = [];
  const errors = [];
  const child = spawn(process.execPath, [orchestrator, spec], {
    cwd: root,
    env: {
      ...process.env,
      E2E_KEEP_DATA: "0",
      E2E_TEST_EMIT_SIGNAL_ON: label,
      E2E_TEST_EMIT_SIGNAL: "SIGTERM",
      E2E_TEST_API_STARTUP_DELAY_MS: "0",
      E2E_TEST_WEB_STARTUP_DELAY_MS: "0",
      ...(label === "api"
        ? { E2E_TEST_API_STARTUP_DELAY_MS: "5000" }
        : { E2E_TEST_WEB_STARTUP_DELAY_MS: "5000" }),
    },
    stdio: ["ignore", "pipe", "pipe"],
  });

  child.stdout.on("data", (chunk) => output.push(chunk.toString()));
  child.stderr.on("data", (chunk) => errors.push(chunk.toString()));

  const timeout = setTimeout(() => {
    console.error(`[regression:${label}] timed out; terminating orchestrator.`);
    child.kill();
  }, 300_000);

  const outcome = await new Promise((resolve, reject) => {
    child.once("error", reject);
    child.once("exit", (code, signal) => resolve({ code, signal }));
  });
  clearTimeout(timeout);

  const stdout = output.join("");
  const stderr = errors.join("");
  const startedMarker = label === "api" ? "API process started" : "Web process started";
  const rootMatch = stdout.match(/\[e2e\] Root: (.+)/);
  const apiPort = parseEndpoint(stdout, "API");
  const webPort = parseEndpoint(stdout, "Web");

  const problems = [];
  if (outcome.signal) {
    problems.push(`orchestrator exited by signal ${outcome.signal}`);
  }
  if (outcome.code !== 143) {
    problems.push(`expected exit code 143 for SIGTERM, got ${outcome.code}`);
  }
  if (!stdout.includes(startedMarker)) {
    problems.push(`missing startup marker "${startedMarker}"`);
  }
  if (/Running \d+ tests/.test(stdout) || /\d+ passed \(/.test(stdout)) {
    problems.push("Playwright started despite cancellation");
  }
  if (!rootMatch) {
    problems.push("temporary root was not reported");
  } else {
    const rootPath = rootMatch[1].trim();
    if (existsSync(rootPath)) {
      problems.push(`temporary root was not removed: ${rootPath}`);
    }
  }
  if (apiPort !== null && !(await waitForPortClosed(apiPort))) {
    problems.push(`API port ${apiPort} is still listening`);
  }
  if (webPort !== null && !(await waitForPortClosed(webPort))) {
    problems.push(`web port ${webPort} is still listening`);
  }

  if (problems.length > 0) {
    console.error(`\n[regression:${label}] FAILED`);
    for (const problem of problems) {
      console.error(` - ${problem}`);
    }
    console.error(`\n--- stdout ---\n${stdout}\n--- stderr ---\n${stderr}`);
    process.exitCode = 1;
    return false;
  }

  console.log(
    `[regression:${label}] ok: exit ${outcome.code}, ${startedMarker.toLowerCase()}, ` +
      `temporary root removed, ports closed.`,
  );
  return true;
}

const apiOk = await runCase("api");
const webOk = await runCase("web");
if (!apiOk || !webOk) {
  process.exit(1);
}
process.exit(0);
