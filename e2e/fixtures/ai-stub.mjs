#!/usr/bin/env node
/**
 * Deterministic loopback OpenAI-compatible provider used only by the AI E2E run.
 *
 * The server deliberately has no dependency on the application code or on any
 * external package. It binds to 127.0.0.1, understands the exact chat-completions
 * request RepoAtlas sends, extracts evidence IDs that are actually present in the
 * prompt, and returns schema-valid assistant/review output for marker-selected
 * scenarios.
 *
 * Security properties:
 * - loopback-only bind;
 * - no API key is required or read;
 * - control endpoints require a random per-run token;
 * - prompts, source snippets and headers are never logged or retained;
 * - only the scenario name and call timestamps are kept in memory.
 */
import { timingSafeEqual } from "node:crypto";
import { createServer } from "node:http";

const HOST = "127.0.0.1";
const PORT = Number(process.env.E2E_AI_STUB_PORT ?? "");
const CONTROL_TOKEN = process.env.E2E_AI_STUB_TOKEN ?? "";
const MODEL = process.env.E2E_AI_STUB_MODEL || "e2e-stub";
const MAX_BODY_BYTES = 2 * 1024 * 1024;
const DELAY_MS = 7_000;
const COMPLETION_PATH = "/v1/chat/completions";

if (!Number.isInteger(PORT) || PORT < 1024 || PORT > 65535) {
  throw new Error("E2E_AI_STUB_PORT must be a port between 1024 and 65535.");
}
if (CONTROL_TOKEN.length < 16) {
  throw new Error("E2E_AI_STUB_TOKEN must contain at least 16 characters.");
}

/** @type {{calls: number, latestScenario: string | null, events: Array<{scenario: string, mode: string, at: number}>}} */
const state = { calls: 0, latestScenario: null, events: [] };

const ASSISTANT_SCENARIOS = [
  "assistant-ok",
  "assistant-multi",
  "assistant-insufficient",
  "assistant-malformed",
  "assistant-429",
  "assistant-500",
  "assistant-delay",
];
const REVIEW_SCENARIOS = [
  "review-ok",
  "review-multi",
  "review-empty",
  "review-malformed",
  "review-429",
  "review-500",
  "review-delay",
];

function sendJson(res, status, payload, extraHeaders = {}) {
  if (res.writableEnded) {
    return;
  }
  const body = Buffer.from(JSON.stringify(payload), "utf8");
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": String(body.length),
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    ...extraHeaders,
  });
  res.end(body);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const declared = Number(req.headers["content-length"] ?? 0);
    if (Number.isFinite(declared) && declared > MAX_BODY_BYTES) {
      reject(Object.assign(new Error("Request body is too large."), { status: 413 }));
      return;
    }
    const chunks = [];
    let total = 0;
    req.on("data", (chunk) => {
      total += chunk.length;
      if (total > MAX_BODY_BYTES) {
        reject(Object.assign(new Error("Request body is too large."), { status: 413 }));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}

function authorized(req) {
  const supplied = req.headers["x-e2e-token"];
  if (typeof supplied !== "string" || supplied.length !== CONTROL_TOKEN.length) {
    return false;
  }
  try {
    return timingSafeEqual(Buffer.from(supplied), Buffer.from(CONTROL_TOKEN));
  } catch {
    return false;
  }
}

function quotedField(body, key) {
  const match = new RegExp(`^${key}:\\s*(.*)$`, "m").exec(body);
  if (!match) {
    return null;
  }
  const raw = match[1].trim();
  try {
    const parsed = JSON.parse(raw);
    return typeof parsed === "string" ? parsed : null;
  } catch {
    return null;
  }
}

function parseEvidenceIds(content) {
  const blocks = [];
  const pattern = /EVIDENCE ITEM (\d+)\s*\n([\s\S]*?)(?=\n\s*EVIDENCE ITEM \d+\s*\n|$)/g;
  let match;
  while ((match = pattern.exec(content)) !== null) {
    const body = match[2];
    const lines = /^lines:\s*(\d+)-(\d+)\s*$/m.exec(body);
    blocks.push({
      index: Number(match[1]),
      id: quotedField(body, "evidence_id"),
      path: quotedField(body, "path"),
      start_line: lines ? Number(lines[1]) : null,
      end_line: lines ? Number(lines[2]) : null,
      type: quotedField(body, "type"),
      relation: quotedField(body, "relation"),
      symbol: quotedField(body, "symbol"),
      snippet: quotedField(body, "snippet_json") ?? "",
    });
  }
  return blocks.filter((block) => typeof block.id === "string" && block.id.length > 0);
}

function scenarioFor(mode, content) {
  const names = mode === "review" ? REVIEW_SCENARIOS : ASSISTANT_SCENARIOS;
  for (const name of names) {
    if (content.includes(`e2e:${name}`)) {
      return name;
    }
  }
  return mode === "review" ? "review-ok" : "assistant-ok";
}

function baseScenario(scenario) {
  return scenario.endsWith("-delay") ? scenario.replace(/-delay$/, "-ok") : scenario;
}

function chooseAssistantEvidence(blocks) {
  return (
    blocks.find((block) => block.snippet.includes("def add")) ??
    blocks.find((block) => block.snippet.includes("left + right")) ??
    blocks[0] ??
    null
  );
}

function chooseReviewEvidence(blocks, scenario) {
  const changed = blocks.filter(
    (block) =>
      block.type === "changed_hunk" ||
      block.type === "changed_symbol" ||
      block.relation === "changed" ||
      block.relation === "changed_symbol",
  );
  return (
    changed.find((block) => block.snippet.includes(`e2e:${scenario}`)) ??
    changed[0] ??
    blocks[0] ??
    null
  );
}

function insufficientAssistant(message) {
  return {
    direct_answer: "The test provider did not find a supported claim in the supplied evidence.",
    explanation: null,
    claims: [],
    missing_evidence: message,
  };
}

function assistantPayload(scenario, content) {
  const blocks = parseEvidenceIds(content);
  const chosen = chooseAssistantEvidence(blocks);
  if (chosen === null) {
    return insufficientAssistant("No evidence IDs were present in the request.");
  }

  const snippet = chosen.snippet || "";
  const describesAdd =
    snippet.includes("def add") ||
    /return\s+left\s*\+\s*right/.test(snippet);
  const location = `${chosen.path} lines ${chosen.start_line}-${chosen.end_line}`;
  const primaryClaim = describesAdd
    ? "The add function returns the sum of its two integer arguments."
    : `The cited evidence comes from ${location}.`;

  if (scenario === "assistant-insufficient") {
    return insufficientAssistant("The test provider returned no supported claim.");
  }

  if (scenario === "assistant-multi") {
    const second = blocks.find((block) => block.id !== chosen.id) ?? chosen;
    const secondaryClaim =
      second.id === chosen.id
        ? describesAdd
          ? "The add function accepts two integer arguments."
          : `The cited evidence covers ${location}.`
        : `The cited evidence also includes ${second.path} lines ${second.start_line}-${second.end_line}.`;
    return {
      direct_answer: describesAdd
        ? "The add function returns the sum of its two integer arguments, as shown by the cited helper code."
        : `The cited repository evidence from ${location} addresses the question.`,
      explanation: "This answer is derived only from the supplied source evidence.",
      claims: [
        {
          text: primaryClaim,
          support: "evidence",
          evidence_ids: [chosen.id],
        },
        {
          text: secondaryClaim,
          support: "evidence",
          evidence_ids: [second.id],
        },
      ],
      missing_evidence: null,
    };
  }

  return {
    direct_answer: describesAdd
      ? "The add function returns the sum of its two integer arguments, as shown by the cited helper code."
      : `The cited repository evidence from ${location} addresses the question.`,
    explanation: "This answer is derived only from the supplied source evidence.",
    claims: [
      {
        text: primaryClaim,
        support: "evidence",
        evidence_ids: [chosen.id],
      },
    ],
    missing_evidence: null,
  };
}

function reviewFinding(block, scenario) {
  const snippet = block.snippet || "";
  const touchesMultiplication = snippet.includes("multiply") || snippet.includes("left * right");
  const changed =
    block.type === "changed_hunk" ||
    block.type === "changed_symbol" ||
    block.relation === "changed" ||
    block.relation === "changed_symbol";
  return {
    category: touchesMultiplication ? "test_coverage" : "correctness",
    severity: "high",
    confidence: "high",
    status: changed ? "confirmed" : "potential",
    title: touchesMultiplication
      ? `E2E review finding (${scenario}): multiplication helper lacks a direct test`
      : `E2E review finding (${scenario}): changed source lacks a focused test`,
    explanation: touchesMultiplication
      ? "The reviewed change adds a multiplication helper, but the supplied review context does not include a focused test for that new path."
      : "The reviewed change modifies repository source, but the supplied review context does not include a focused test for the changed path.",
    why_it_matters:
      "The changed behavior can regress without a test that exercises the modified code path.",
    remediation: touchesMultiplication
      ? "Add a unit test that covers the multiplication helper and its edge cases."
      : "Add a focused test for the changed code path before merging.",
    evidence_ids: [block.id],
  };
}

function reviewPayload(scenario, content) {
  if (scenario === "review-empty") {
    return { findings: [], missing_context: null };
  }
  const blocks = parseEvidenceIds(content);
  const chosen = chooseReviewEvidence(blocks, scenario);
  if (chosen === null) {
    return {
      findings: [],
      missing_context: "No review evidence IDs were present in the request.",
    };
  }
  const findings = [reviewFinding(chosen, scenario)];
  if (scenario === "review-multi") {
    const second = blocks.find((block) => block.id !== chosen.id);
    if (second) {
      findings.push(reviewFinding(second, scenario));
    }
  }
  return { findings, missing_context: null };
}

function completionBody(content) {
  return {
    id: "chatcmpl-e2e-stub",
    object: "chat.completion",
    created: 0,
    model: MODEL,
    choices: [
      {
        index: 0,
        message: { role: "assistant", content },
        finish_reason: "stop",
      },
    ],
    usage: { prompt_tokens: 100, completion_tokens: 50, total_tokens: 150 },
  };
}

function chatPayload(body) {
  let request;
  try {
    request = JSON.parse(body);
  } catch {
    return { error: "The request body is not valid JSON." };
  }
  if (!request || typeof request !== "object" || !Array.isArray(request.messages)) {
    return { error: "The request does not contain chat messages." };
  }
  const content = request.messages
    .map((message) =>
      message && typeof message.content === "string" ? message.content : "",
    )
    .join("\n\n");
  if (!content.trim()) {
    return { error: "The request messages are empty." };
  }
  const mode = content.includes("REVIEW_SCOPE_JSON:") ? "review" : "assistant";
  return { mode, content };
}

async function handleCompletion(req, res) {
  let body;
  try {
    body = await readBody(req);
  } catch (error) {
    sendJson(res, error.status ?? 400, { error: { message: error.message } });
    return;
  }

  const parsed = chatPayload(body);
  if (parsed.error) {
    sendJson(res, 400, { error: { message: parsed.error } });
    return;
  }

  const { mode, content } = parsed;
  const scenario = scenarioFor(mode, content);
  state.calls += 1;
  state.latestScenario = scenario;
  state.events.push({ scenario, mode, at: Date.now() });
  if (state.events.length > 50) {
    state.events.shift();
  }

  if (scenario.endsWith("-429")) {
    sendJson(
      res,
      429,
      { error: { message: "E2E rate limit", type: "rate_limit_error" } },
      { "Retry-After": "60" },
    );
    return;
  }
  if (scenario.endsWith("-500")) {
    sendJson(res, 500, {
      error: { message: "E2E provider failure", type: "server_error" },
    });
    return;
  }
  if (scenario.endsWith("-malformed")) {
    sendJson(res, 200, completionBody("E2E malformed provider output"));
    return;
  }

  const effective = baseScenario(scenario);
  const payload =
    mode === "review" ? reviewPayload(effective, content) : assistantPayload(effective, content);
  const contentString = JSON.stringify(payload);

  if (scenario.endsWith("-delay")) {
    const timer = setTimeout(() => {
      sendJson(res, 200, completionBody(contentString));
    }, DELAY_MS);
    timer.unref();
    res.on("close", () => clearTimeout(timer));
    return;
  }

  sendJson(res, 200, completionBody(contentString));
}

const server = createServer(async (req, res) => {
  const rawUrl = req.url ?? "/";
  let url;
  try {
    url = new URL(rawUrl, `http://${HOST}:${PORT}`);
  } catch {
    sendJson(res, 400, { error: { message: "Invalid request URL." } });
    return;
  }

  if (url.pathname === "/__e2e/health" && req.method === "GET") {
    sendJson(res, 200, { status: "ok", service: "repoatlas-ai-stub" });
    return;
  }

  if (url.pathname.startsWith("/__e2e/")) {
    if (!authorized(req)) {
      sendJson(res, 401, { error: { message: "Control endpoint token is required." } });
      return;
    }
    if (url.pathname === "/__e2e/state" && req.method === "GET") {
      sendJson(res, 200, {
        calls: state.calls,
        latest_scenario: state.latestScenario,
        scenarios: state.events,
      });
      return;
    }
    if (url.pathname === "/__e2e/reset" && req.method === "POST") {
      state.calls = 0;
      state.latestScenario = null;
      state.events.length = 0;
      sendJson(res, 200, { ok: true });
      return;
    }
    sendJson(res, 404, { error: { message: "Unknown control endpoint." } });
    return;
  }

  if (url.pathname !== COMPLETION_PATH) {
    sendJson(res, 404, { error: { message: "Not found." } });
    return;
  }
  if (req.method !== "POST") {
    sendJson(res, 405, { error: { message: "Only POST is supported." } }, { Allow: "POST" });
    return;
  }
  const contentType = String(req.headers["content-type"] ?? "").split(";", 1)[0].trim().toLowerCase();
  if (contentType !== "application/json") {
    sendJson(res, 415, { error: { message: "A JSON request body is required." } });
    return;
  }

  try {
    await handleCompletion(req, res);
  } catch (error) {
    console.error(`[ai-stub] request failed: ${error instanceof Error ? error.message : String(error)}`);
    sendJson(res, 500, { error: { message: "The stub could not process the request." } });
  }
});

server.on("clientError", (_error, socket) => {
  if (socket.writable) {
    socket.end("HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n");
  }
});

server.listen(PORT, HOST, () => {
  console.log(`[ai-stub] listening on http://${HOST}:${PORT} (model ${MODEL})`);
});

function shutdown(signal) {
  console.log(`[ai-stub] received ${signal}; shutting down.`);
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 2_000).unref();
}

process.on("SIGINT", () => shutdown("SIGINT"));
process.on("SIGTERM", () => shutdown("SIGTERM"));
