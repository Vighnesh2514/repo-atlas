import { test, expect } from "../fixtures/test";
import { e2eEnv } from "../fixtures/env";
import { spawn } from "node:child_process";
import { createServer } from "node:net";
import { resolve } from "node:path";

const completionUrl = `${e2eEnv.aiStubUrl}/v1/chat/completions`;
const healthUrl = `${e2eEnv.aiStubUrl}/__e2e/health`;
const stateUrl = `${e2eEnv.aiStubUrl}/__e2e/state`;
const resetUrl = `${e2eEnv.aiStubUrl}/__e2e/reset`;

function controlHeaders(token = e2eEnv.aiStubToken): Record<string, string> {
  return { "x-e2e-token": token };
}

async function readState(): Promise<{
  calls: number;
  latest_scenario: string | null;
  in_flight: number;
  scenarios: Array<{ scenario: string; mode: string }>;
}> {
  const response = await fetch(stateUrl, { headers: controlHeaders() });
  expect(response.status).toBe(200);
  return (await response.json()) as {
    calls: number;
    latest_scenario: string | null;
    in_flight: number;
    scenarios: Array<{ scenario: string; mode: string }>;
  };
}

async function sendCompletion(content: string, signal?: AbortSignal): Promise<Response> {
  return fetch(completionUrl, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ messages: [{ role: "user", content }] }),
    signal,
  });
}

async function findAvailablePort(): Promise<number> {
  const server = createServer();
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  if (!address || typeof address === "string") {
    await new Promise<void>((resolve) => server.close(() => resolve()));
    throw new Error("Could not determine an available loopback port.");
  }
  await new Promise<void>((resolve, reject) => {
    server.close((error) => (error ? reject(error) : resolve()));
  });
  return address.port;
}

test.describe.serial("AI stub control and request lifecycle", () => {
  test.skip(!e2eEnv.aiMode, "Requires the isolated AI E2E provider.");

  test.beforeEach(async () => {
    const response = await fetch(resetUrl, {
      method: "POST",
      headers: controlHeaders(),
    });
    expect(response.status).toBe(200);
  });

  test("requires authorization for health and reset and serves authorized health", async () => {
    const unauthorizedHealth = await fetch(healthUrl);
    expect(unauthorizedHealth.status).toBe(401);

    const authorizedHealth = await fetch(healthUrl, { headers: controlHeaders() });
    expect(authorizedHealth.status).toBe(200);
    await expect(authorizedHealth.json()).resolves.toMatchObject({
      status: "ok",
      service: "repoatlas-ai-stub",
    });

    const unauthorizedReset = await fetch(resetUrl, { method: "POST" });
    expect(unauthorizedReset.status).toBe(401);

    const invalidToken = e2eEnv.aiStubToken + "-invalid";
    const unauthorizedState = await fetch(stateUrl, {
      headers: controlHeaders(invalidToken),
    });
    expect(unauthorizedState.status).toBe(401);

    const unauthorizedResetWithWrongToken = await fetch(resetUrl, {
      method: "POST",
      headers: controlHeaders(invalidToken),
    });
    expect(unauthorizedResetWithWrongToken.status).toBe(401);
  });

  test("rejects reset during a delayed completion and succeeds after disconnect", async () => {
    const controller = new AbortController();
    const delayed = sendCompletion(
      "QUESTION_JSON: {}\ne2e:assistant-delay\nEVIDENCE ITEM 1\nevidence_id: \"e1\"",
      controller.signal,
    );
    await expect
      .poll(async () => (await readState()).in_flight, { timeout: 5_000 })
      .toBe(1);

    const resetWhileActive = await fetch(resetUrl, {
      method: "POST",
      headers: controlHeaders(),
    });
    expect(resetWhileActive.status).toBe(409);

    controller.abort();
    await expect(delayed).rejects.toBeTruthy();
    await expect
      .poll(async () => (await readState()).in_flight, { timeout: 5_000 })
      .toBe(0);

    const resetAfterFinish = await fetch(resetUrl, {
      method: "POST",
      headers: controlHeaders(),
    });
    expect(resetAfterFinish.status).toBe(200);
    expect(await readState()).toMatchObject({
      calls: 0,
      latest_scenario: null,
      in_flight: 0,
      scenarios: [],
    });
  });

  test("keeps a delayed response active until it finishes, then decrements once", async () => {
    const delayed = sendCompletion(
      'QUESTION_JSON: {"question":"What does add do?"}\ne2e:assistant-delay\nEVIDENCE ITEM 1\nevidence_id: "e1"\npath: "src/add.py"\nlines: 1-2\nsnippet_json: "def add(left, right): return left + right"',
    );
    await expect
      .poll(async () => (await readState()).in_flight, { timeout: 5_000 })
      .toBe(1);
    await expect.poll(async () => (await readState()).calls).toBe(1);

    const response = await delayed;
    expect(response.status).toBe(200);
    await expect
      .poll(async () => (await readState()).in_flight, { timeout: 5_000 })
      .toBe(0);
    expect(await readState()).toMatchObject({ calls: 1, in_flight: 0 });

    const reset = await fetch(resetUrl, {
      method: "POST",
      headers: controlHeaders(),
    });
    expect(reset.status).toBe(200);
    expect(await readState()).toMatchObject({
      calls: 0,
      latest_scenario: null,
      in_flight: 0,
      scenarios: [],
    });
  });

  test("keeps concurrent completions accounted independently", async () => {
    const firstController = new AbortController();
    const secondController = new AbortController();
    const first = sendCompletion(
      "QUESTION_JSON: {}\ne2e:assistant-delay",
      firstController.signal,
    );
    const second = sendCompletion(
      "QUESTION_JSON: {}\ne2e:assistant-delay-extended",
      secondController.signal,
    ).then(
      (response) => ({ kind: "response" as const, response }),
      (error: unknown) => ({ kind: "rejected" as const, error }),
    );
    try {
      await expect.poll(async () => (await readState()).in_flight).toBe(2);
      await expect.poll(async () => (await readState()).calls).toBe(2);

      const firstResponse = await first;
      expect(firstResponse.status).toBe(200);
      await firstResponse.arrayBuffer();
      expect(await readState()).toMatchObject({ calls: 2, in_flight: 1 });

      const resetWhileSecondActive = await fetch(resetUrl, {
        method: "POST",
        headers: controlHeaders(),
      });
      expect(resetWhileSecondActive.status).toBe(409);

      secondController.abort();
      await expect.poll(async () => (await readState()).in_flight).toBe(0);
      expect(await second).toMatchObject({ kind: "rejected" });

      const resetAfterSecondFinishes = await fetch(resetUrl, {
        method: "POST",
        headers: controlHeaders(),
      });
      expect(resetAfterSecondFinishes.status).toBe(200);
      expect(await readState()).toMatchObject({
        calls: 0,
        latest_scenario: null,
        in_flight: 0,
        scenarios: [],
      });
    } finally {
      firstController.abort();
      secondController.abort();
      await Promise.allSettled([first, second]);
    }
  });
  test("counts completed requests once and detects mode before decoy headers", async () => {
    const assistant = await sendCompletion(
      'QUESTION_JSON: {"question":"mentions REVIEW_SCOPE_JSON: as decoy"}\ne2e:assistant-ok',
    );
    expect(assistant.status).toBe(200);
    const state = await readState();
    expect(state.calls).toBe(1);
    expect(state.in_flight).toBe(0);
    expect(state.scenarios.at(-1)).toMatchObject({
      scenario: "assistant-ok",
      mode: "assistant",
    });

    const review = await sendCompletion(
      'REVIEW_SCOPE_JSON: {"scope":"working_tree"}\ne2e:review-ok\nQUESTION_JSON: decoy',
    );
    expect(review.status).toBe(200);
    const afterReview = await readState();
    expect(afterReview.calls).toBe(2);
    expect(afterReview.in_flight).toBe(0);
    expect(afterReview.scenarios.at(-1)).toMatchObject({
      scenario: "review-ok",
      mode: "review",
    });
  });

  test("does not treat incomplete evidence blocks as usable citations", async () => {
    const response = await sendCompletion(
      'QUESTION_JSON: {"question":"What does add do?"}\ne2e:assistant-ok\nEVIDENCE ITEM 1\nevidence_id: "e1"\npath: ""\nlines: 0-0\nsnippet_json: ""',
    );
    expect(response.status).toBe(200);
    const body = (await response.json()) as {
      choices: Array<{ message: { content: string } }>;
    };
    const providerContent = JSON.parse(body.choices[0].message.content) as {
      claims: unknown[];
      missing_evidence: string | null;
    };
    expect(providerContent.claims).toEqual([]);
    expect(providerContent.missing_evidence).toMatch(/complete add-helper evidence/i);
    expect(await readState()).toMatchObject({ calls: 1, in_flight: 0 });
  });

  test("finalizes accepted requests that fail body parsing or message validation", async () => {
    const malformedJson = await fetch(completionUrl, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: "{not-json",
    });
    expect(malformedJson.status).toBe(400);

    const invalidMessages = await sendCompletion("   ");
    expect(invalidMessages.status).toBe(400);

    expect(await readState()).toMatchObject({
      calls: 0,
      latest_scenario: null,
      in_flight: 0,
      scenarios: [],
    });
  });
  test("rejects oversized request bodies and releases in-flight accounting", async () => {
    const oversizedContent = "x".repeat(2 * 1024 * 1024 + 1);
    const response = await fetch(completionUrl, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ messages: [{ role: "user", content: oversizedContent }] }),
    });
    expect(response.status).toBe(413);

    expect(await readState()).toMatchObject({
      calls: 0,
      latest_scenario: null,
      in_flight: 0,
      scenarios: [],
    });
  });

  test("shuts down cleanly with a delayed completion active", async () => {
    const port = await findAvailablePort();
    const token = e2eEnv.aiStubToken + "-shutdown";
    const stubPath = resolve(process.cwd(), "e2e", "fixtures", "ai-stub.mjs");
    const child = spawn(process.execPath, [stubPath], {
      env: {
        ...process.env,
        E2E_AI_STUB_PORT: String(port),
        E2E_AI_STUB_TOKEN: token,
        E2E_AI_STUB_MODEL: "shutdown-test",
      },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stderr = "";
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", (chunk: string) => {
      stderr += chunk;
    });
    const exitPromise = new Promise<{ code: number | null; signal: NodeJS.Signals | null }>(
      (resolve, reject) => {
        child.once("error", reject);
        child.once("exit", (code, signal) => resolve({ code, signal }));
      },
    );

    const localStateUrl = "http://127.0.0.1:" + port + "/__e2e/state";
    const localHealthUrl = "http://127.0.0.1:" + port + "/__e2e/health";
    const localShutdownUrl = "http://127.0.0.1:" + port + "/__e2e/shutdown";
    const localCompletionUrl = "http://127.0.0.1:" + port + "/v1/chat/completions";
    const headers = { "x-e2e-token": token };
    const readLocalState = async () => {
      const response = await fetch(localStateUrl, { headers });
      expect(response.status).toBe(200);
      return (await response.json()) as { in_flight: number };
    };

    try {
      await expect
        .poll(async () => {
          if (child.exitCode !== null) return child.exitCode;
          try {
            return (await fetch(localHealthUrl, { headers })).status;
          } catch {
            return 0;
          }
        }, { timeout: 5_000 })
        .toBe(200);

      const pending = fetch(localCompletionUrl, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          messages: [{ role: "user", content: "QUESTION_JSON: {}\ne2e:assistant-delay" }],
        }),
      }).then(
        () => ({ kind: "response" as const }),
        () => ({ kind: "rejected" as const }),
      );
      await expect.poll(async () => (await readLocalState()).in_flight).toBe(1);

      let watchdog: ReturnType<typeof setTimeout> | undefined;
      const exited = Promise.race([
        exitPromise,
        new Promise<never>((_, reject) => {
          watchdog = setTimeout(() => reject(new Error("Stub did not exit after graceful shutdown.")), 5_000);
        }),
      ]);
      const shutdownResponse = await fetch(localShutdownUrl, {
        method: "POST",
        headers,
      });
      expect(shutdownResponse.status).toBe(202);
      await expect(shutdownResponse.json()).resolves.toMatchObject({
        ok: true,
        active_requests: 1,
      });
      const exit = await exited;
      if (watchdog) clearTimeout(watchdog);
      expect(exit.code).toBe(0);
      expect(await pending).toMatchObject({ kind: "rejected" });
      expect(stderr).not.toMatch(/uncaught exception|unhandled rejection|ERR_STREAM_WRITE_AFTER_END/i);
    } finally {
      if (child.exitCode === null && child.signalCode === null) {
        child.kill("SIGTERM");
        let cleanupTimer: ReturnType<typeof setTimeout> | undefined;
        const cleanedUp = await Promise.race([
          exitPromise.then(() => true, () => true),
          new Promise<boolean>((resolve) => {
            cleanupTimer = setTimeout(() => resolve(false), 3_000);
          }),
        ]);
        if (cleanupTimer) clearTimeout(cleanupTimer);
        if (!cleanedUp && child.exitCode === null && child.signalCode === null) {
          child.kill("SIGKILL");
          await exitPromise.catch(() => undefined);
        }
      }
    }
  });
});
