import path from "node:path";

import { test, expect } from "../fixtures/test";
import { e2eEnv } from "../fixtures/env";
import {
  architectureSelectors,
  changesSelectors,
  impactSelectors,
  repositorySelectors,
  reviewSelectors,
} from "../support/selectors";

test.describe("reliability and state cleanup", () => {
  test("marks impact and review results stale after a Git refresh and clears them on re-run", async ({
    page,
    repoFactory,
  }) => {
    const { repository } = await repoFactory.create();
    await page.goto(`/changes?repo=${repository.id}`);

    const analyzeChanges = page.getByRole("button", { name: "Analyze changes" }).first();
    await expect(analyzeChanges).toBeVisible();
    await analyzeChanges.click();
    await expect(page.getByRole("button", { name: "Refresh analysis" })).toBeVisible({
      timeout: 30_000,
    });

    const reviewButton = page.getByRole("button", { name: reviewSelectors.start }).first();
    await expect(reviewButton).toBeEnabled({ timeout: 30_000 });
    await reviewButton.click();
    const reviewDialog = page.getByRole("dialog", { name: reviewSelectors.dialogName });
    await expect(reviewDialog).toBeVisible({ timeout: 45_000 });
    const consent = reviewDialog.getByRole("checkbox");
    if ((await consent.count()) > 0) {
      await consent.check();
    }
    await reviewDialog
      .getByRole("button", { name: reviewSelectors.consentAndReview })
      .click();
    await expect(page.getByText(reviewSelectors.insufficient, { exact: true })).toBeVisible({
      timeout: 30_000,
    });

    await page.getByRole("button", { name: changesSelectors.refresh, exact: true }).click();
    await expect(page.getByText(reviewSelectors.staleImpact)).toBeVisible();
    await expect(page.getByText(reviewSelectors.staleReview)).toBeVisible();

    await page.getByRole("button", { name: "Re-run analysis" }).click();
    await expect(page.getByText(reviewSelectors.staleImpact)).toHaveCount(0, {
      timeout: 30_000,
    });
    await expect(page.getByText(reviewSelectors.staleReview)).toBeVisible();

    await page.getByRole("button", { name: "Review current changes" }).click();
    const rerunDialog = page.getByRole("dialog", { name: reviewSelectors.dialogName });
    await expect(rerunDialog).toBeVisible({ timeout: 45_000 });
    const rerunConsent = rerunDialog.getByRole("checkbox");
    if ((await rerunConsent.count()) > 0) {
      await rerunConsent.check();
    }
    await rerunDialog.getByRole("button", { name: reviewSelectors.sendReview }).click();
    await expect(page.getByText(reviewSelectors.insufficient, { exact: true })).toBeVisible({
      timeout: 30_000,
    });
    await expect(page.getByText(reviewSelectors.staleReview)).toHaveCount(0);
  });

  test("resets page-specific state when switching repositories", async ({
    page,
    repoFactory,
  }) => {
    const first = await repoFactory.create();
    const second = await repoFactory.create({ mutate: false });

    await page.goto(`/explorer?repo=${first.repository.id}`);
    await page.getByRole("button", { name: /^src/ }).click();
    await page.getByRole("button", { name: /helpers\.py/ }).click();
    await expect(page.getByText(/def add\(left/)).toBeVisible();

    await page.getByLabel("Repository", { exact: true }).selectOption(String(second.repository.id));
    await expect(page).toHaveURL(new RegExp(`/explorer\\?repo=${second.repository.id}`));
    await expect(page.getByText("No file selected")).toBeVisible();

    await page.goto(`/impact?repo=${first.repository.id}&path=src%2Fhelpers.py`);
    const analyze = page.getByRole("button", { name: impactSelectors.analyzeFile });
    await expect(analyze).toBeEnabled();
    await analyze.click();
    await expect(page.getByText(impactSelectors.summary)).toBeVisible({ timeout: 30_000 });

    await page
      .getByLabel(impactSelectors.repository)
      .selectOption(String(second.repository.id));
    await expect(page).toHaveURL(new RegExp(`/impact\\?repo=${second.repository.id}`));
    await expect(page.getByText("Select a file to analyze")).toBeVisible();
  });

  test("persists URL and localStorage repository selection and falls back for invalid ids", async ({
    page,
    repoFactory,
  }) => {
    const first = await repoFactory.create({ mutate: false });
    const second = await repoFactory.create({ mutate: false });

    await page.goto("/");
    const currentRepository = page.getByLabel("Current repository");
    await expect(currentRepository).toBeVisible();
    await currentRepository.selectOption(String(second.repository.id));

    const exploreLink = page.getByRole("link", { name: /explore files/i });
    await expect(exploreLink).toHaveAttribute(
      "href",
      `/explorer?repo=${second.repository.id}`,
    );
    await expect
      .poll(() => page.evaluate(() => localStorage.getItem("repoatlas.selected-repository")))
      .toBe(String(second.repository.id));

    await page.reload();
    await expect(page.getByLabel("Current repository")).toHaveValue(
      String(second.repository.id),
    );

    await page.goto("/explorer?repo=999999");
    await expect(page.getByLabel("Repository", { exact: true })).toHaveValue(String(second.repository.id));
    await expect(page).toHaveURL(/repo=999999/);

    await page.goto("/explorer");
    await expect(page.getByLabel("Repository", { exact: true })).toHaveValue(String(second.repository.id));
    await expect(page.getByLabel("Repository", { exact: true })).not.toHaveValue(String(first.repository.id));
    await expect(page.getByRole("button", { name: /^src/ })).toBeVisible();
  });

  test("shows readiness and unsupported-file guidance", async ({ page, repoFactory }) => {
    const unscanned = await repoFactory.create({ scan: false });
    await page.goto(`/explorer?repo=${unscanned.repository.id}`);
    await expect(page.getByText(repositorySelectors.readiness.unscanned)).toBeVisible();

    const scanned = await repoFactory.create();
    await page.goto(`/explorer?repo=${scanned.repository.id}`);
    await page.getByRole("button", { name: /notes\.txt/ }).click();
    await expect(page.getByText("Plain text notes.", { exact: false })).toBeVisible();
    await expect(page.getByText(repositorySelectors.readiness.unsupportedFile)).toBeVisible();
  });

  test("rejects invalid, nonexistent and duplicate imports", async ({ page, repoFactory }) => {
    await page.goto("/repositories");
    const pathInput = page.getByLabel(repositorySelectors.pathInput);
    const importButton = page.getByRole("button", {
      name: repositorySelectors.importButton,
    });

    await pathInput.fill("relative/path");
    await importButton.click();
    await expect(page.locator('p[role="alert"]')).toContainText(/absolute directory path/i);

    await pathInput.fill(path.join(e2eEnv.root, "missing-repository"));
    await importButton.click();
    await expect(page.locator('p[role="alert"]')).toContainText(/does not exist/i);

    const duplicate = await repoFactory.create({ scan: false });
    await pathInput.fill(duplicate.fixture.path);
    await importButton.click();
    await expect(page.locator('p[role="alert"]')).toContainText(/already registered/i);
  });

  test("language filter changes the visible graph scope", async ({ page, repoFactory }) => {
    const { repository } = await repoFactory.create();
    await page.goto(`/architecture?repo=${repository.id}`);
    await expect(page.getByText(architectureSelectors.heading)).toBeVisible();
    const pythonGraphResponse = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === `/api/v1/repos/${repository.id}/graph` &&
        url.searchParams.get("language") === "python" &&
        response.status() === 200
      );
    });
    await page.getByLabel(architectureSelectors.languageFilter).selectOption("python");
    const graph = (await (await pythonGraphResponse).json()) as {
      nodes: Array<{ path?: string }>;
      edges: unknown[];
    };
    expect(graph.nodes.length).toBeGreaterThan(0);
    expect(graph.nodes.some((node) => node.path?.endsWith(".py"))).toBe(true);
    await expect(
      page.getByText(`${graph.nodes.length} nodes · ${graph.edges.length} edges`),
    ).toBeVisible();
  });
});
