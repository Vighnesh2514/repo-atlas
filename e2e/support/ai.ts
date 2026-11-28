import { expect } from "@playwright/test";

import { e2eEnv, isLoopbackHost } from "../fixtures/env";

export interface AIStubEvent {
  scenario: string;
  mode: string;
  at: number;
}

export interface AIStubState {
  calls: number;
  latest_scenario: string | null;
  scenarios: AIStubEvent[];
}

function requireStubConfiguration(): { url: string; token: string } {
  if (!e2eEnv.aiMode || !e2eEnv.aiStubUrl || !e2eEnv.aiStubToken) {
    throw new Error("The AI stub is only available through npm run test:e2e:ai.");
  }
  const parsed = new URL(e2eEnv.aiStubUrl);
  if (!isLoopbackHost(parsed.hostname) || parsed.protocol !== "http:") {
    throw new Error(`The AI stub URL must be loopback HTTP, got ${e2eEnv.aiStubUrl}.`);
  }
  return { url: e2eEnv.aiStubUrl, token: e2eEnv.aiStubToken };
}

async function control(pathname: string, init: RequestInit = {}): Promise<Response> {
  const { url, token } = requireStubConfiguration();
  const response = await fetch(`${url}${pathname}`, {
    ...init,
    headers: {
      "x-e2e-token": token,
      ...(init.headers ?? {}),
    },
    cache: "no-store",
    signal: AbortSignal.timeout(10_000),
  });
  if (!response.ok) {
    throw new Error(
      `AI stub control ${pathname} failed with HTTP ${response.status}: ${await response.text()}`,
    );
  }
  return response;
}

export async function getAIStubState(): Promise<AIStubState> {
  const response = await control("/__e2e/state");
  return (await response.json()) as AIStubState;
}

export async function resetAIStub(): Promise<void> {
  await control("/__e2e/reset", { method: "POST" });
}

export async function expectProviderCalls(expected: number): Promise<void> {
  await expect
    .poll(async () => (await getAIStubState()).calls, {
      timeout: 30_000,
      intervals: [100, 250, 500, 1_000],
    })
    .toBe(expected);
}

export async function expectLatestScenario(scenario: string): Promise<void> {
  await expect
    .poll(async () => (await getAIStubState()).latest_scenario, {
      timeout: 30_000,
      intervals: [100, 250, 500, 1_000],
    })
    .toBe(scenario);
}

export function aiQuestion(marker: string, base = "What does the add function do?"): string {
  return `${base} [e2e:${marker}]`;
}

export function aiStubMarker(scenario: string): string {
  return `e2e:${scenario}`;
}
