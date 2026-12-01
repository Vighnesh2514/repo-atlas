import { test, expect } from "../fixtures/test";
import { type Response, type Locator } from "@playwright/test";
import { createTestRepo, type TestRepo } from "../fixtures/test-repo";
import { e2eEnv } from "../fixtures/env";
import {
  deleteAllRepositories,
  registerRepository,
  startScan,
  waitForScan,
  type Repository,
} from "../support/api";
import {
  aiQuestion,
  expectLatestScenario,
  expectProviderCalls,
  getAIStubState,
  resetAIStub,
} from "../support/ai";
import { assistantSelectors } from "../support/selectors";

interface AIEvidence {
  id: string;
  path: string;
  start_line: number;
  end_line: number;
  snippet: string;
}

interface AICitation {
  evidence_id: string;
  path: string;
  start_line: number;
  end_line: number;
}

interface AIPreviewPayload {
  can_send: boolean;
  blocking_reasons: string[];
  provider: { name: string; model: string | null; local: boolean };
  consent: { current: boolean; config_fingerprint: string };
  evidence: AIEvidence[];
  payload_hash: string;
}

interface AIAskPayload {
  status: "answered" | "insufficient_evidence";
  citations: AICitation[];
  evidence_ids: string[];
  answer: {
    direct_answer: string;
    claims: Array<{
      text: string;
      support: "supported" | "inferred";
      evidence_ids: string[];
      citations: AICitation[];
    }>;
    confidence: { label: string; reason: string };
  };
}

type AssistantSubmitResult = {
  dialog: Locator;
  askResponse: Response;
};

async function submitQuestion(
  page: import("@playwright/test").Page,
  question: string,
): Promise<AssistantSubmitResult> {
  await expect(
    page.getByText("openai_compatible/e2e-stub", { exact: true }).first(),
  ).toBeVisible();
  await page.getByLabel(assistantSelectors.question).fill(question);
  await page.getByRole("button", { name: assistantSelectors.review, exact: true }).click();
  const dialog = page.getByRole("dialog", { name: assistantSelectors.dialogName });
  await expect(dialog).toBeVisible();
  const consent = dialog.getByRole("checkbox");
  if ((await consent.count()) > 0) {
    await consent.check();
  }
  const send = dialog.getByRole("button", { name: assistantSelectors.consentAndSend });
  await expect(send).toBeEnabled();

  const askResponsePromise: Promise<Response> = page.waitForResponse(
    (response) => {
      const url = new URL(response.url());
      return url.pathname.includes("/ai/ask");
    },
  );
  await send.click();
  const askResponse = await askResponsePromise;
  return { dialog, askResponse };
}

test.describe.serial("grounded AI assistant with the loopback provider", () => {
  test.skip(!e2eEnv.aiMode, "Requires the isolated AI E2E provider.");

  let fixture: TestRepo;
  let repository: Repository;

  test.beforeAll(async ({ api }) => {
    await deleteAllRepositories(api);
    fixture = createTestRepo({
      name: "repoatlas-ai-assistant",
      variant: "assistant-grounding",
    });
    repository = await registerRepository(api, fixture.path);
    await startScan(api, repository.id);
    const run = await waitForScan(api, repository.id);
    expect(run.status).toBe("completed");
    expect(repository.id).toBeGreaterThan(0);
  });

  test.afterAll(async ({ api }) => {
    await deleteAllRepositories(api);
  });

  test.beforeEach(async ({ api }) => {
    await resetAIStub();
    // Consent is server-side per repository and outlives a single test, so
    // revoke it here so every test starts from "No active consent."
    await api.delete(`/api/v1/repos/${repository.id}/ai/consent`);
  });

  test("answers with validated citations from the add helper and blocks transmission after consent is revoked", async ({
    page,
    api,
  }) => {
    await page.goto("/assistant");
    const assistantRepo = page.getByLabel("Assistant repository");
    await expect(assistantRepo).toBeVisible();
    if ((await assistantRepo.inputValue()) !== String(repository.id)) {
      await assistantRepo.selectOption(String(repository.id));
    }

    await expect(page.getByText("openai_compatible/e2e-stub", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("No active consent", { exact: true })).toBeVisible();

    const question = aiQuestion("assistant-ok");
    await page.getByLabel(assistantSelectors.question).fill(question);
    const previewResponsePromise = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === `/api/v1/repos/${repository.id}/ai/preview` &&
        response.request().method() === "POST"
      );
    });
    await page.getByRole("button", { name: assistantSelectors.review, exact: true }).click();
    const previewResponse = await previewResponsePromise;
    expect(previewResponse.status()).toBe(200);
    const preview = (await previewResponse.json()) as AIPreviewPayload;

    expect(preview.provider).toEqual({
      name: "openai_compatible",
      model: "e2e-stub",
      local: true,
    });
    expect(preview.evidence.length).toBeGreaterThan(0);
    expect(preview.blocking_reasons).toContain("ai_consent_required");
    expect(preview.blocking_reasons).not.toContain("insufficient_evidence");
    expect(preview.blocking_reasons).not.toContain("context_too_large");

    const dialog = page.getByRole("dialog", { name: assistantSelectors.dialogName });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText("Review before sending", { exact: true })).toBeVisible();
    await expect(dialog.getByText("Local provider", { exact: true })).toBeVisible();
    await expect(
      dialog.getByText(`openai_compatible/e2e-stub`, { exact: true }),
    ).toBeVisible();

    // The add-helper evidence must be present in the preview.
    const addEvidence = preview.evidence.find((item) =>
      item.snippet.includes("def add") || item.snippet.includes("left + right"),
    );
    expect(addEvidence).toBeDefined();
    expect(addEvidence!.path).toContain("src/helpers.py");
    await expect(dialog.getByText(addEvidence!.path, { exact: true }).first()).toBeVisible();
    await expect(
      dialog
        .getByText(`${addEvidence!.start_line}-${addEvidence!.end_line}`, {
          exact: true,
        })
        .first(),
    ).toBeVisible();

    expect(preview.consent.current).toBe(false);
    const consent = dialog.getByRole("checkbox");
    const send = dialog.getByRole("button", { name: assistantSelectors.consentAndSend });
    await expect(consent).toBeVisible();
    await expect(send).toBeDisabled();
    expect((await getAIStubState()).calls).toBe(0);

    await consent.check();
    await expect(send).toBeEnabled();
    expect((await getAIStubState()).calls).toBe(0);

    const askResponsePromise = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === `/api/v1/repos/${repository.id}/ai/ask` &&
        response.request().method() === "POST"
      );
    });
    await send.click();
    const askResponse = await askResponsePromise;
    expect(askResponse.status()).toBe(200);
    const answer = (await askResponse.json()) as AIAskPayload;

    expect(answer.status).toBe("answered");
    expect(answer.citations.length).toBeGreaterThan(0);
    const citation = answer.citations[0];
    expect(answer.evidence_ids).toContain(citation.evidence_id);
    const matchingEvidence = preview.evidence.find(
      (item) => item.id === citation.evidence_id,
    );
    expect(matchingEvidence).toBeDefined();
    // The citation must point at the add helper, not at unrelated evidence.
    expect(citation.path).toContain("src/helpers.py");
    expect(citation.path).toBe(matchingEvidence!.path);
    expect(citation.start_line).toBe(matchingEvidence!.start_line);
    expect(citation.end_line).toBe(matchingEvidence!.end_line);
    expect(
      answer.answer.claims.some(
        (claim) =>
          claim.support === "supported" &&
          claim.evidence_ids.includes(citation.evidence_id),
      ),
    ).toBe(true);
    expect(answer.answer.direct_answer.toLowerCase()).toContain("add");

    await expect(page.getByText(answer.answer.direct_answer, { exact: true })).toBeVisible();
    await expect(page.getByText("Claims", { exact: true })).toBeVisible();
    await expect(page.getByText("Supported", { exact: true })).toBeVisible();
    await expectProviderCalls(1);
    await expectLatestScenario("assistant-ok");

    const citationLink = page.locator(
      `a[title="${citation.path}:${citation.start_line}-${citation.end_line}"]`,
    );
    await expect(citationLink).toBeVisible();
    const href = await citationLink.getAttribute("href");
    expect(href).toBeTruthy();
    const citationUrl = new URL(href!, e2eEnv.webUrl);
    expect(citationUrl.pathname).toBe("/explorer");
    expect(citationUrl.searchParams.get("repo")).toBe(String(repository.id));
    expect(citationUrl.searchParams.get("path")).toBe(citation.path);
    expect(citationUrl.searchParams.get("line")).toBe(String(citation.start_line));
    expect(citationUrl.searchParams.get("endLine")).toBe(String(citation.end_line));

    const popupPromise = page.waitForEvent("popup");
    await citationLink.click();
    const sourcePage = await popupPromise;
    await sourcePage.waitForLoadState("domcontentloaded");
    const sourceUrl = new URL(sourcePage.url());
    expect(sourceUrl.pathname).toBe("/explorer");
    expect(sourceUrl.searchParams.get("repo")).toBe(String(repository.id));
    expect(sourceUrl.searchParams.get("path")).toBe(citation.path);
    expect(sourceUrl.searchParams.get("line")).toBe(String(citation.start_line));
    expect(sourceUrl.searchParams.get("endLine")).toBe(String(citation.end_line));
    await expect(sourcePage.getByText(citation.path, { exact: true })).toBeVisible();
    const focusedLine = sourcePage.locator(`[data-line="${citation.start_line}"]`);
    await expect(focusedLine).toBeVisible();
    await expect(focusedLine).toHaveClass(/bg-accent\/10/);
    await sourcePage.close();

    await page.getByRole("button", { name: "Revoke consent" }).click();
    await expect(page.getByText("No active consent", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Revoke consent" })).toHaveCount(0);
    await expectProviderCalls(1);

    await page
      .getByLabel(assistantSelectors.question)
      .fill(aiQuestion("assistant-ok", "Explain the add function again."));
    await page.getByRole("button", { name: assistantSelectors.review, exact: true }).click();
    const revokedDialog = page.getByRole("dialog", { name: assistantSelectors.dialogName });
    await expect(revokedDialog).toBeVisible();
    await expect(revokedDialog.getByRole("checkbox")).toBeVisible();
    await expect(
      revokedDialog.getByRole("button", { name: assistantSelectors.consentAndSend }),
    ).toBeDisabled();
    await revokedDialog.getByRole("button", { name: "Cancel" }).click();
    await expect(revokedDialog).toHaveCount(0);
    await expectProviderCalls(1);

    const blocked = await api.post(`/api/v1/repos/${repository.id}/ai/ask`, {
      data: { question: aiQuestion("assistant-ok", "Blocked without consent") },
    });
    expect(blocked.status()).toBe(409);
    const blockedBody = (await blocked.json()) as { error?: { code?: string } };
    expect(blockedBody.error?.code).toBe("ai_consent_required");
    await expectProviderCalls(1);
  });

  test("treats ambiguous prompt text as assistant via structural detection", async ({
    page,
    api,
  }) => {
    await page.goto("/assistant");
    const assistantRepo = page.getByLabel("Assistant repository");
    await expect(assistantRepo).toBeVisible();
    if ((await assistantRepo.inputValue()) !== String(repository.id)) {
      await assistantRepo.selectOption(String(repository.id));
    }
    await expect(page.getByText("openai_compatible/e2e-stub", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("No active consent", { exact: true })).toBeVisible();

    // The question body itself quotes a review section header, but the backend
    // prompt places QUESTION_JSON: first, so structural detection must keep this
    // an assistant request.
    const question = aiQuestion(
      "assistant-ok",
      'What does add do? The text "REVIEW_SCOPE_JSON:" appears here as a decoy.',
    );
    await page.getByLabel(assistantSelectors.question).fill(question);
    const previewResponsePromise = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === `/api/v1/repos/${repository.id}/ai/preview` &&
        response.request().method() === "POST"
      );
    });
    await page.getByRole("button", { name: assistantSelectors.review, exact: true }).click();
    const previewResponse = await previewResponsePromise;
    expect(previewResponse.status()).toBe(200);
    const preview = (await previewResponse.json()) as AIPreviewPayload;

    const addEvidence = preview.evidence.find((item) =>
      item.snippet.includes("def add") || item.snippet.includes("left + right"),
    );
    expect(addEvidence).toBeDefined();
    expect(preview.blocking_reasons).toContain("ai_consent_required");
    expect(preview.blocking_reasons).not.toContain("insufficient_evidence");

    const dialog = page.getByRole("dialog", { name: assistantSelectors.dialogName });
    await expect(dialog).toBeVisible();
    const consent = dialog.getByRole("checkbox");
    await consent.check();
    const send = dialog.getByRole("button", { name: assistantSelectors.consentAndSend });
    await expect(send).toBeEnabled();

    const askResponsePromise = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === `/api/v1/repos/${repository.id}/ai/ask` &&
        response.request().method() === "POST"
      );
    });
    await send.click();
    const askResponse = await askResponsePromise;
    expect(askResponse.status()).toBe(200);
    const answer = (await askResponse.json()) as AIAskPayload;
    expect(answer.status).toBe("answered");
    expect(answer.citations.length).toBeGreaterThan(0);
    await expectProviderCalls(1);
    await expectLatestScenario("assistant-ok");
  });

  test("captures real API statuses for provider failures and never fabricates a successful answer", async ({
    page,
    api,
  }) => {
    await page.goto("/assistant");
    const assistantRepo = page.getByLabel("Assistant repository");
    await expect(assistantRepo).toBeVisible();
    if ((await assistantRepo.inputValue()) !== String(repository.id)) {
      await assistantRepo.selectOption(String(repository.id));
    }
    await expect(page.getByText("openai_compatible/e2e-stub", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("No active consent", { exact: true })).toBeVisible();

    async function captureFailure(marker: string, expectedStatus: number) {
      const { dialog, askResponse } = await submitQuestion(
        page,
        aiQuestion(marker),
      );
      expect(askResponse.status()).toBe(expectedStatus);
      const alert = dialog.getByRole("alert");
      await expect(alert).toBeVisible({ timeout: 30_000 });
      return { dialog };
    }

    const rateLimited = await captureFailure("assistant-429", 429);
    await expectProviderCalls(1);
    await expectLatestScenario("assistant-429");
    await rateLimited.dialog.getByRole("button", { name: "Cancel" }).click();

    // The backend maps a provider HTTP 500 to provider_unavailable, which the
    // API reports as HTTP 503.
    const unavailable = await captureFailure("assistant-500", 503);
    await expectProviderCalls(2);
    await expectLatestScenario("assistant-500");
    await unavailable.dialog.getByRole("button", { name: "Cancel" }).click();

    // The stub delays 7s while the provider timeout is 5s, so the backend
    // normalizes this to a 504 timeout.
    const timedOut = await captureFailure("assistant-delay", 504);
    await expectProviderCalls(3);
    await expectLatestScenario("assistant-delay");
    await timedOut.dialog.getByRole("button", { name: "Cancel" }).click();

    const { dialog: malformedDialog, askResponse: malformedResponse } = await submitQuestion(
      page,
      aiQuestion("assistant-malformed"),
    );
    expect(malformedResponse.status()).toBe(200);
    const malformedBody = (await malformedResponse.json()) as AIAskPayload;
    expect(malformedBody.status).toBe("insufficient_evidence");
    expect(malformedBody.citations).toHaveLength(0);
    await expectProviderCalls(4);
    await expectLatestScenario("assistant-malformed");
    await page.getByRole("button", { name: "Clear" }).click();

    const { dialog: insufficientDialog, askResponse: insufficientResponse } = await submitQuestion(
      page,
      aiQuestion("assistant-insufficient"),
    );
    expect(insufficientResponse.status()).toBe(200);
    const insufficientBody = (await insufficientResponse.json()) as AIAskPayload;
    expect(insufficientBody.status).toBe("insufficient_evidence");
    expect(insufficientBody.citations).toHaveLength(0);
    await expectProviderCalls(5);
    await expectLatestScenario("assistant-insufficient");
  });
});
