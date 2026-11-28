import { test, expect } from "../fixtures/test";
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

async function submitQuestion(
  page: import("@playwright/test").Page,
  question: string,
): Promise<import("@playwright/test").Locator> {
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
  await send.click();
  return dialog;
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

  test.beforeEach(async () => {
    await resetAIStub();
  });

  test("answers with validated citations and blocks transmission after consent is revoked", async ({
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
    const firstEvidence = preview.evidence[0];
    await expect(dialog.getByText(firstEvidence.path, { exact: true }).first()).toBeVisible();
    await expect(
      dialog
        .getByText(`${firstEvidence.start_line}-${firstEvidence.end_line}`, {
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

  test("normalizes provider failures and never fabricates a successful answer", async ({
    page,
  }) => {
    await page.goto("/assistant");
    const assistantRepo = page.getByLabel("Assistant repository");
    await expect(assistantRepo).toBeVisible();
    if ((await assistantRepo.inputValue()) !== String(repository.id)) {
      await assistantRepo.selectOption(String(repository.id));
    }
    await expect(page.getByText("openai_compatible/e2e-stub", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("No active consent", { exact: true })).toBeVisible();

    const rateLimited = await submitQuestion(page, aiQuestion("assistant-429"));
    await expect(rateLimited.getByRole("alert")).toContainText(/rate limited/i, {
      timeout: 30_000,
    });
    await expectProviderCalls(1);
    await expectLatestScenario("assistant-429");
    await rateLimited.getByRole("button", { name: "Cancel" }).click();

    const unavailable = await submitQuestion(page, aiQuestion("assistant-500"));
    await expect(unavailable.getByRole("alert")).toContainText(/unavailable/i, {
      timeout: 30_000,
    });
    await expectProviderCalls(2);
    await expectLatestScenario("assistant-500");
    await unavailable.getByRole("button", { name: "Cancel" }).click();

    const timedOut = await submitQuestion(page, aiQuestion("assistant-delay"));
    await expect(timedOut.getByRole("alert")).toContainText(/timed out/i, {
      timeout: 30_000,
    });
    await expectProviderCalls(3);
    await expectLatestScenario("assistant-delay");
    await timedOut.getByRole("button", { name: "Cancel" }).click();

    await submitQuestion(page, aiQuestion("assistant-malformed"));
    await expect(page.getByText("Insufficient evidence", { exact: true })).toBeVisible({
      timeout: 30_000,
    });
    await expect(page.getByText(assistantSelectors.insufficient)).toBeVisible();
    await expectProviderCalls(4);
    await expectLatestScenario("assistant-malformed");
    await page.getByRole("button", { name: "Clear" }).click();

    await submitQuestion(page, aiQuestion("assistant-insufficient"));
    await expect(page.getByText("Insufficient evidence", { exact: true })).toBeVisible({
      timeout: 30_000,
    });
    await expectProviderCalls(5);
    await expectLatestScenario("assistant-insufficient");
  });
});
