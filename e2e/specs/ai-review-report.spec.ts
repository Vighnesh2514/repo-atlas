import { readFileSync } from "node:fs";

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
  expectLatestScenario,
  expectProviderCalls,
  getAIStubState,
  resetAIStub,
} from "../support/ai";
import { reviewSelectors } from "../support/selectors";

interface ReviewEvidence {
  id: string;
  path: string;
  start_line: number;
  end_line: number;
  evidence_type: string;
  relation: string;
  revision: string;
  snippet: string;
}

interface ReviewCitation {
  evidence_id: string;
  path: string;
  start_line: number;
  end_line: number;
  revision: string | null;
  evidence_type: string | null;
  symbol: string | null;
}

interface ReviewFinding {
  id: string;
  category: string;
  severity: string;
  confidence: string;
  status: string;
  title: string;
  explanation: string;
  why_it_matters: string | null;
  remediation: string | null;
  path: string | null;
  start_line: number | null;
  end_line: number | null;
  revision: string | null;
  evidence_ids: string[];
  citations: ReviewCitation[];
}

interface ReviewPreviewPayload {
  can_send: boolean;
  blocking_reasons: string[];
  provider: { name: string; model: string | null; local: boolean };
  consent: { current: boolean; config_fingerprint: string };
  evidence: ReviewEvidence[];
  changed_files: Array<{ path: string; change_type: string; staged: boolean; unstaged: boolean; untracked: boolean; binary: boolean; indexed: boolean }>;
  payload_hash: string;
}

interface ReviewResultPayload {
  status: "reviewed" | "no_findings" | "insufficient_evidence";
  findings: ReviewFinding[];
  report_id: string | null;
  evidence_ids: string[];
  warnings: string[];
}

async function openReviewPreview(
  page: import("@playwright/test").Page,
  repoId: number,
): Promise<{ preview: ReviewPreviewPayload; dialog: import("@playwright/test").Locator }> {
  // Wait for the Git status to load so that clicking "Review changes" actually
  // triggers a preview request instead of a no-op while status is null.
  await expect(page.getByTestId("git-head-short")).toBeVisible();
  const previewResponsePromise = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      url.pathname === `/api/v1/repos/${repoId}/review/preview` &&
      response.request().method() === "POST"
    );
  });
  await page.getByRole("button", { name: reviewSelectors.start }).first().click();
  const previewResponse = await previewResponsePromise;
  expect(previewResponse.status()).toBe(200);
  const preview = (await previewResponse.json()) as ReviewPreviewPayload;
  const dialog = page.getByRole("dialog", { name: reviewSelectors.dialogName });
  await expect(dialog).toBeVisible();
  return { preview, dialog };
}

async function confirmReview(
  page: import("@playwright/test").Page,
  repoId: number,
  dialog: import("@playwright/test").Locator,
): Promise<ReviewResultPayload> {
  const consent = dialog.getByRole("checkbox");
  if ((await consent.count()) > 0) {
    await expect(consent).toBeVisible();
    await consent.check();
  }
  const send = dialog.getByRole("button", { name: reviewSelectors.consentAndReview });
  await expect(send).toBeEnabled();
  const resultResponsePromise = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      url.pathname === `/api/v1/repos/${repoId}/review` &&
      response.request().method() === "POST"
    );
  });
  await send.click();
  const resultResponse = await resultResponsePromise;
  expect(resultResponse.status()).toBe(200);
  return (await resultResponse.json()) as ReviewResultPayload;
}

test.describe.serial("validated AI review and report exports", () => {
  test.skip(!e2eEnv.aiMode, "Requires the isolated AI E2E provider.");

  let successFixture: TestRepo;
  let successRepository: Repository;
  let failureFixture: TestRepo;
  let failureRepository: Repository;
  let multiFixture: TestRepo;
  let multiRepository: Repository;
  let emptyFixture: TestRepo;
  let emptyRepository: Repository;
  let rateLimitFixture: TestRepo;
  let rateLimitRepository: Repository;
  let serverErrorFixture: TestRepo;
  let serverErrorRepository: Repository;
  let timeoutFixture: TestRepo;
  let timeoutRepository: Repository;

  test.beforeAll(async ({ api }) => {
    await deleteAllRepositories(api);
    successFixture = createTestRepo({
      name: "repoatlas-ai-review-success",
      variant: "review-success",
      aiScenario: "review-ok",
    });
    successRepository = await registerRepository(api, successFixture.path);
    await startScan(api, successRepository.id);
    expect((await waitForScan(api, successRepository.id)).status).toBe("completed");

    failureFixture = createTestRepo({
      name: "repoatlas-ai-review-malformed",
      variant: "review-malformed",
      aiScenario: "review-malformed",
    });
    failureRepository = await registerRepository(api, failureFixture.path);
    await startScan(api, failureRepository.id);
    expect((await waitForScan(api, failureRepository.id)).status).toBe("completed");

    multiFixture = createTestRepo({
      name: "repoatlas-ai-review-multi",
      variant: "review-multi",
      aiScenario: "review-multi",
    });
    multiRepository = await registerRepository(api, multiFixture.path);
    await startScan(api, multiRepository.id);
    expect((await waitForScan(api, multiRepository.id)).status).toBe("completed");

    emptyFixture = createTestRepo({
      name: "repoatlas-ai-review-empty",
      variant: "review-empty",
      aiScenario: "review-empty",
    });
    emptyRepository = await registerRepository(api, emptyFixture.path);
    await startScan(api, emptyRepository.id);
    expect((await waitForScan(api, emptyRepository.id)).status).toBe("completed");

    rateLimitFixture = createTestRepo({
      name: "repoatlas-ai-review-429",
      variant: "review-429",
      aiScenario: "review-429",
    });
    rateLimitRepository = await registerRepository(api, rateLimitFixture.path);
    await startScan(api, rateLimitRepository.id);
    expect((await waitForScan(api, rateLimitRepository.id)).status).toBe("completed");

    serverErrorFixture = createTestRepo({
      name: "repoatlas-ai-review-500",
      variant: "review-500",
      aiScenario: "review-500",
    });
    serverErrorRepository = await registerRepository(api, serverErrorFixture.path);
    await startScan(api, serverErrorRepository.id);
    expect((await waitForScan(api, serverErrorRepository.id)).status).toBe("completed");

    timeoutFixture = createTestRepo({
      name: "repoatlas-ai-review-delay",
      variant: "review-delay",
      aiScenario: "review-delay",
    });
    timeoutRepository = await registerRepository(api, timeoutFixture.path);
    await startScan(api, timeoutRepository.id);
    expect((await waitForScan(api, timeoutRepository.id)).status).toBe("completed");
  });

  test.afterAll(async ({ api }) => {
    await deleteAllRepositories(api);
  });

  test.beforeEach(async () => {
    await resetAIStub();
  });

  test("returns validated findings and exports safe Markdown and JSON reports", async (
    { page },
    testInfo,
  ) => {
    await page.goto(`/changes?repo=${successRepository.id}`);
    await expect(page.getByText("AI code review", { exact: true })).toBeVisible();
    await expect(page.getByText(/Explicit source-transmission consent is required/i)).toBeVisible({
      timeout: 30_000,
    });

    const { preview, dialog } = await openReviewPreview(page, successRepository.id);
    expect(preview.provider).toEqual({
      name: "openai_compatible",
      model: "e2e-stub",
      local: true,
    });
    expect(preview.consent.current).toBe(false);
    expect(preview.evidence.length).toBeGreaterThan(0);
    expect(preview.changed_files.length).toBeGreaterThan(0);
    expect(preview.blocking_reasons).toContain("ai_consent_required");
    for (const reason of [
      "no_changes_in_scope",
      "insufficient_evidence",
      "insufficient_changed_evidence",
      "context_too_large",
    ]) {
      expect(preview.blocking_reasons).not.toContain(reason);
    }

    await expect(dialog.getByText("Review before sending", { exact: true })).toBeVisible();
    await expect(dialog.getByText("Local provider", { exact: true })).toBeVisible();
    await expect(dialog.getByText("openai_compatible/e2e-stub", { exact: true })).toBeVisible();
    const markedEvidence = preview.evidence.find((item) =>
      item.snippet.includes("e2e:review-ok"),
    );
    expect(markedEvidence).toBeDefined();
    expect(
      markedEvidence!.relation === "changed" ||
        markedEvidence!.evidence_type.startsWith("changed"),
    ).toBe(true);
    await expect(dialog.getByText(markedEvidence!.path, { exact: true }).first()).toBeVisible();

    const consent = dialog.getByRole("checkbox");
    const send = dialog.getByRole("button", { name: reviewSelectors.consentAndReview });
    await expect(consent).toBeVisible();
    await expect(send).toBeDisabled();
    expect((await getAIStubState()).calls).toBe(0);

    await consent.check();
    await expect(send).toBeEnabled();
    expect((await getAIStubState()).calls).toBe(0);

    const result = await confirmReview(page, successRepository.id, dialog);
    expect(result.status).toBe("reviewed");
    expect(result.findings.length).toBeGreaterThan(0);
    expect(result.report_id).toMatch(/^rep_[a-f0-9]{32}$/);
    const finding = result.findings[0];
    expect(finding.evidence_ids.length).toBeGreaterThan(0);
    expect(finding.citations.length).toBeGreaterThan(0);
    expect(markedEvidence!.id).toBe(finding.evidence_ids[0]);
    expect(finding.path).toBe(markedEvidence!.path);
    expect(finding.start_line).toBe(markedEvidence!.start_line);
    expect(finding.end_line).toBe(markedEvidence!.end_line);
    expect(finding.start_line).not.toBeNull();
    expect(finding.end_line).not.toBeNull();
    await expectProviderCalls(1);
    await expectLatestScenario("review-ok");

    await expect(page.getByText("reviewed", { exact: true })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText(finding.title, { exact: true })).toBeVisible();
    const findingCard = page.locator("li").filter({ hasText: finding.title });
    await expect(findingCard.getByText(finding.severity, { exact: true })).toBeVisible();
    await expect(findingCard.getByText(finding.status, { exact: true })).toBeVisible();
    await expect(
      findingCard.getByText(finding.category.replaceAll("_", " "), { exact: true }),
    ).toBeVisible();
    await expect(
      findingCard.getByText(`${finding.confidence} confidence`, { exact: true }),
    ).toBeVisible();

    const openLink = findingCard.getByRole("link", { name: "open", exact: true });
    await expect(openLink).toBeVisible();
    const sourceHref = await openLink.getAttribute("href");
    expect(sourceHref).toBeTruthy();
    const sourceUrl = new URL(sourceHref!, e2eEnv.webUrl);
    expect(sourceUrl.pathname).toBe("/explorer");
    expect(sourceUrl.searchParams.get("repo")).toBe(String(successRepository.id));
    expect(sourceUrl.searchParams.get("path")).toBe(finding.path);
    expect(sourceUrl.searchParams.get("line")).toBe(String(finding.start_line));
    expect(sourceUrl.searchParams.get("endLine")).toBe(String(finding.end_line));

    const sourcePage = await page.context().newPage();
    await sourcePage.goto(sourceHref!);
    await expect(sourcePage.getByText(finding.path!, { exact: true })).toBeVisible();
    const focusedLine = sourcePage.locator(`[data-line="${finding.start_line}"]`);
    await expect(focusedLine).toBeVisible();
    await expect(focusedLine).toHaveClass(/bg-accent\/10/);
    await sourcePage.close();

    const exportMarkdown = page.getByRole("button", { name: "Export Markdown" });
    const exportJson = page.getByRole("button", { name: "Export JSON" });
    await expect(exportMarkdown).toBeEnabled();
    await expect(exportJson).toBeEnabled();

    const markdownDownloadPromise = page.waitForEvent("download");
    await exportMarkdown.click();
    const markdownDownload = await markdownDownloadPromise;
    const markdownPath = testInfo.outputPath("review-report.md");
    await markdownDownload.saveAs(markdownPath);
    const markdown = readFileSync(markdownPath, "utf8");
    expect(markdownDownload.suggestedFilename()).toMatch(
      /^repoatlas-review-[A-Za-z0-9._-]+-rep_[a-f0-9]{8}\.md$/,
    );
    expect(markdown).toContain("# RepoAtlas Review Report");
    expect(markdown).toContain(finding.title);
    expect(markdown).toContain(finding.path!);
    expect(markdown).toContain(result.report_id!);
    expect(markdown).not.toContain(successFixture.path);
    expect(markdown).not.toContain("sk-");
    expect(markdown).not.toContain("e2e:review-ok");
    expect(markdown).not.toMatch(/[A-Za-z]:[\\/]/);

    const jsonDownloadPromise = page.waitForEvent("download");
    await exportJson.click();
    const jsonDownload = await jsonDownloadPromise;
    const jsonPath = testInfo.outputPath("review-report.json");
    await jsonDownload.saveAs(jsonPath);
    const jsonText = readFileSync(jsonPath, "utf8");
    expect(jsonDownload.suggestedFilename()).toMatch(
      /^repoatlas-review-[A-Za-z0-9._-]+-rep_[a-f0-9]{8}\.json$/,
    );
    const report = JSON.parse(jsonText) as {
      schema_version: string;
      report: { report_id: string; status: string };
      findings: ReviewFinding[];
      citations: ReviewCitation[];
    };
    expect(report.schema_version).toBe("1.0");
    expect(report.report.report_id).toBe(result.report_id);
    expect(report.report.status).toBe("reviewed");
    const exported = report.findings.find((item) => item.id === finding.id);
    expect(exported).toBeDefined();
    expect(exported).toMatchObject({
      id: finding.id,
      title: finding.title,
      severity: finding.severity,
      category: finding.category,
      status: finding.status,
      confidence: finding.confidence,
      path: finding.path,
      start_line: finding.start_line,
      end_line: finding.end_line,
    });
    expect(exported!.evidence_ids).toEqual(finding.evidence_ids);
    expect(exported!.citations).toEqual(finding.citations);
    expect(jsonText).not.toContain(successFixture.path);
    expect(jsonText).not.toContain("sk-");
    expect(jsonText).not.toContain("e2e:review-ok");
    expect(jsonText).not.toMatch(/[A-Za-z]:[\\/]/);
    await expectProviderCalls(1);
  });

  test("does not export a malformed or unvalidated review", async ({ page }) => {
    await page.goto(`/changes?repo=${failureRepository.id}`);
    await expect(page.getByText("AI code review", { exact: true })).toBeVisible();
    await expect(page.getByText(/Explicit source-transmission consent is required/i)).toBeVisible({
      timeout: 30_000,
    });

    const { dialog } = await openReviewPreview(page, failureRepository.id);
    const result = await confirmReview(page, failureRepository.id, dialog);
    expect(result.status).toBe("insufficient_evidence");
    expect(result.findings).toHaveLength(0);
    expect(result.report_id).toBeNull();
    await expectProviderCalls(1);
    await expectLatestScenario("review-malformed");

    await expect(
      page.getByText(reviewSelectors.insufficient, { exact: true }),
    ).toBeVisible({ timeout: 30_000 });
    await expect(
      page.getByText("Export is available only for validated reviews."),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Export Markdown" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Export JSON" })).toBeDisabled();
    await expectProviderCalls(1);
  });

  test("returns multiple validated findings with consistent evidence and citations", async ({
    page,
  }) => {
    await page.goto(`/changes?repo=${multiRepository.id}`);
    await expect(page.getByText("AI code review", { exact: true })).toBeVisible();

    const { preview, dialog } = await openReviewPreview(page, multiRepository.id);
    expect(preview.provider).toEqual({
      name: "openai_compatible",
      model: "e2e-stub",
      local: true,
    });
    expect(preview.consent.current).toBe(false);
    expect(preview.blocking_reasons).toContain("ai_consent_required");

    const consent = dialog.getByRole("checkbox");
    await consent.check();
    const send = dialog.getByRole("button", { name: reviewSelectors.consentAndReview });
    await expect(send).toBeEnabled();

    const resultResponsePromise = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === `/api/v1/repos/${multiRepository.id}/review` &&
        response.request().method() === "POST"
      );
    });
    await send.click();
    const resultResponse = await resultResponsePromise;
    expect(resultResponse.status()).toBe(200);
    const result = (await resultResponse.json()) as ReviewResultPayload;

    expect(result.status).toBe("reviewed");
    expect(result.findings.length).toBeGreaterThanOrEqual(2);
    expect(result.report_id).toMatch(/^rep_[a-f0-9]{32}$/);
    await expectProviderCalls(1);
    await expectLatestScenario("review-multi");

    for (const finding of result.findings) {
      expect(finding.evidence_ids.length).toBeGreaterThan(0);
      expect(finding.citations.length).toBeGreaterThan(0);
      expect(finding.status).toBe("confirmed");
      expect(finding.severity).toBe("high");
      expect(["correctness", "test_coverage"]).toContain(finding.category);
      // Every finding must cite changed-source evidence only.
      for (const evidenceId of finding.evidence_ids) {
        expect(preview.evidence.some((item) => item.id === evidenceId)).toBe(true);
      }
    }

    await expect(page.getByText("reviewed", { exact: true })).toBeVisible({ timeout: 30_000 });
    await expectProviderCalls(1);
  });

  test("returns legitimate no_findings with no fabricated findings and exportable report", async (
    { page },
    testInfo,
  ) => {
    await page.goto(`/changes?repo=${emptyRepository.id}`);
    await expect(page.getByText("AI code review", { exact: true })).toBeVisible();

    const { dialog } = await openReviewPreview(page, emptyRepository.id);
    expect(dialog).toBeVisible();

    const consent = dialog.getByRole("checkbox");
    await consent.check();
    const send = dialog.getByRole("button", { name: reviewSelectors.consentAndReview });
    await expect(send).toBeEnabled();

    const resultResponsePromise = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === `/api/v1/repos/${emptyRepository.id}/review` &&
        response.request().method() === "POST"
      );
    });
    await send.click();
    const resultResponse = await resultResponsePromise;
    expect(resultResponse.status()).toBe(200);
    const result = (await resultResponse.json()) as ReviewResultPayload;

    // `review-empty` returns no findings, which the backend validates as no_findings.
    expect(result.status).toBe("no_findings");
    expect(result.findings).toHaveLength(0);
    // Backend rules allow exporting no_findings reviews, so a report_id is minted.
    expect(result.report_id).toMatch(/^rep_[a-f0-9]{32}$/);
    await expectProviderCalls(1);
    await expectLatestScenario("review-empty");

    await expect(
      page.getByText("No evidence-backed findings were returned."),
    ).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole("button", { name: "Export Markdown" })).toBeEnabled();
    await expect(page.getByRole("button", { name: "Export JSON" })).toBeEnabled();

    const markdownDownloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export Markdown" }).click();
    const markdownDownload = await markdownDownloadPromise;
    const markdownPath = testInfo.outputPath("review-report-no-findings.md");
    await markdownDownload.saveAs(markdownPath);
    const markdown = readFileSync(markdownPath, "utf8");
    expect(markdown).toContain("# RepoAtlas Review Report");
    expect(markdown).toContain("No evidence-backed findings were returned for this review.");
    expect(markdown).toContain(result.report_id!);
    expect(markdown).not.toContain(emptyFixture.path);
    expect(markdown).not.toContain("e2e:review-empty");

    const jsonDownloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export JSON" }).click();
    const jsonDownload = await jsonDownloadPromise;
    const jsonPath = testInfo.outputPath("review-report-no-findings.json");
    await jsonDownload.saveAs(jsonPath);
    const report = JSON.parse(readFileSync(jsonPath, "utf8")) as {
      schema_version: string;
      report: { report_id: string; status: string };
      findings: ReviewFinding[];
    };
    expect(report.schema_version).toBe("1.0");
    expect(report.report.report_id).toBe(result.report_id);
    expect(report.report.status).toBe("no_findings");
    expect(report.findings).toEqual([]);
    await expectProviderCalls(1);
  });

  test("normalizes review provider failures without fabricating findings", async ({
    page,
  }) => {
    async function captureReviewFailure(
      repoId: number,
      expectedStatus: number,
    ) {
      await page.goto(`/changes?repo=${repoId}`);
      await expect(page.getByText("AI code review", { exact: true })).toBeVisible();
      const { dialog } = await openReviewPreview(page, repoId);
      const consent = dialog.getByRole("checkbox");
      await consent.check();
      const send = dialog.getByRole("button", { name: reviewSelectors.consentAndReview });
      await expect(send).toBeEnabled();

      const resultResponsePromise = page.waitForResponse((response) => {
        const url = new URL(response.url());
        return (
          url.pathname === `/api/v1/repos/${repoId}/review` &&
          response.request().method() === "POST"
        );
      });
      await send.click();
      const resultResponse = await resultResponsePromise;
      expect(resultResponse.status()).toBe(expectedStatus);
      const alert = dialog.getByRole("alert");
      await expect(alert).toBeVisible({ timeout: 30_000 });
      return { dialog };
    }

    const rateLimited = await captureReviewFailure(
      rateLimitRepository.id,
      429,
    );
    await expectProviderCalls(1);
    await expectLatestScenario("review-429");
    await rateLimited.dialog.getByRole("button", { name: "Cancel" }).click();

    // The backend maps a provider HTTP 500 to provider_unavailable, which the
    // API reports as HTTP 503.
    const unavailable = await captureReviewFailure(
      serverErrorRepository.id,
      503,
    );
    await expectProviderCalls(2);
    await expectLatestScenario("review-500");
    await unavailable.dialog.getByRole("button", { name: "Cancel" }).click();

    // The stub delays 7s while the provider timeout is 5s, so the backend
    // normalizes this to a 504 timeout.
    const timedOut = await captureReviewFailure(
      timeoutRepository.id,
      504,
    );
    await expectProviderCalls(3);
    await expectLatestScenario("review-delay");
    await timedOut.dialog.getByRole("button", { name: "Cancel" }).click();

    await expectProviderCalls(3);
  });

  test("returns honest insufficient-evidence for empty review output with no exportable report", async ({
    page,
  }) => {
    await page.goto(`/changes?repo=${failureRepository.id}`);
    await expect(page.getByText("AI code review", { exact: true })).toBeVisible();

    const { dialog } = await openReviewPreview(page, failureRepository.id);
    const result = await confirmReview(page, failureRepository.id, dialog);
    expect(result.status).toBe("insufficient_evidence");
    expect(result.findings).toHaveLength(0);
    expect(result.report_id).toBeNull();
    await expectProviderCalls(1);
    await expectLatestScenario("review-malformed");

    await expect(
      page.getByText(reviewSelectors.insufficient, { exact: true }),
    ).toBeVisible({ timeout: 30_000 });
    await expect(
      page.getByText("Export is available only for validated reviews."),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Export Markdown" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Export JSON" })).toBeDisabled();
    await expectProviderCalls(1);
  });
});
