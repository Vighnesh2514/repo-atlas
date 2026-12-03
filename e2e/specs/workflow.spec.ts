import { test, expect } from "../fixtures/test";
import { createTestRepo, type TestRepo } from "../fixtures/test-repo";
import { deleteAllRepositories, findRepositoryByPath, type Repository } from "../support/api";
import {
  architectureSelectors,
  assistantSelectors,
  changesSelectors,
  explorerSelectors,
  impactSelectors,
  repositorySelectors,
  reviewSelectors,
  settingsSelectors,
} from "../support/selectors";
import { collectRenderedValues } from "../support/secret-surface";

test.describe.serial("complete user workflow", () => {
  let fixture: TestRepo;
  let repoId = 0;

  test.beforeAll(async ({ api }) => {
    await deleteAllRepositories(api);
  });

  test.afterAll(async ({ api }) => {
    await deleteAllRepositories(api);
  });

  test("imports and indexes a repository through the UI", async ({ page, api }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Dashboard" })).toBeVisible();
    await expect(page.getByText("Connected", { exact: true })).toBeVisible();
    await expect(page.getByText("v0.1.0")).toBeVisible();
    await expect(page.getByText("No repositories yet")).toBeVisible();

    await page.goto("/repositories");
    await expect(page.getByText("No repositories registered")).toBeVisible();

    fixture = createTestRepo();
    await page.getByLabel(repositorySelectors.pathInput).fill(fixture.path);
    await page.getByRole("button", { name: repositorySelectors.importButton }).click();
    await expect(page.getByText(`${fixture.name} registered`, { exact: false })).toBeVisible();
    await expect(page.getByRole("heading", { name: fixture.name })).toBeVisible();

    let repository: Repository | undefined;
    await expect
      .poll(
        async () => {
          repository = await findRepositoryByPath(api, fixture.path);
          return repository?.status ?? "missing";
        },
        { timeout: 90_000, intervals: [250, 500, 1_000] },
      )
      .toBe("ready");

    expect(repository).toBeDefined();
    repoId = repository!.id;
    expect(repository!.file_count).toBeGreaterThan(0);
    expect(repository!.symbol_count).toBeGreaterThan(0);
    expect(repository!.dependency_count).toBeGreaterThan(0);

    await expect(page.getByText(repositorySelectors.statusReady, { exact: true })).toBeVisible({
      timeout: 30_000,
    });
    await expect(page.getByText(fixture.path, { exact: true })).toBeVisible();
  });

  test("explores files, architecture and impact", async ({ page }) => {
    await page.goto(`/explorer?repo=${repoId}`);
    await expect(page.getByRole("combobox", { name: "Repository" })).toHaveValue(String(repoId));
    await page.getByRole("button", { name: /^src/ }).click();
    await page.getByRole("button", { name: /helpers\.py/ }).click();
    await expect(page.getByText(/def add\(left/)).toBeVisible();
    await expect(page.getByText("Read-only")).toBeVisible();

    await page.getByRole("tab", { name: explorerSelectors.symbolsTab, exact: true }).click();
    await expect(
      page.getByRole("button", {
        name: new RegExp(`fn\\s+${fixture.markers.symbol}\\b`),
      }),
    ).toBeVisible();

    await page.getByRole("tab", { name: explorerSelectors.filesTab, exact: true }).click();
    await page.getByLabel(explorerSelectors.fileSearch).fill("core.py");
    await expect(page.getByRole("button", { name: /core\.py/ })).toBeVisible();

    await page.goto(`/architecture?repo=${repoId}`);
    await expect(page.getByText(architectureSelectors.heading)).toBeVisible();
    const pythonGraphResponse = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === `/api/v1/repos/${repoId}/graph` &&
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
    await expect(page.getByText("Languages", { exact: true })).toBeVisible();

    await page.goto(`/impact?repo=${repoId}&path=${encodeURIComponent("src/helpers.py")}`);
    const analyze = page.getByRole("button", { name: impactSelectors.analyzeFile });
    await expect(analyze).toBeEnabled();
    await analyze.click();
    await expect(page.getByText(impactSelectors.summary)).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole("heading", { name: impactSelectors.directDependents, exact: true })).toBeVisible();
    await expect(
      page.getByTestId("impact-direct-dependents").getByText(/core\.py/).first(),
    ).toBeVisible();
  });

  test("shows Git changes, AI review and assistant consent flows", async ({ page, api }) => {
    await page.goto(`/changes?repo=${repoId}`);
    await expect(page.getByText("main", { exact: true })).toBeVisible();
    const gitStatusResponse = await api.get(`/api/v1/repos/${repoId}/git/status`);
    expect(gitStatusResponse.status()).toBe(200);
    const gitStatus = (await gitStatusResponse.json()) as { head_short?: string };
    expect(gitStatus.head_short).toMatch(/^[0-9a-f]{7}$/);
    await expect(page.getByTestId("git-head-short")).toHaveText(gitStatus.head_short!);
    await expect(page.getByText("1 staged", { exact: true })).toBeVisible();
    await expect(page.getByText("1 unstaged", { exact: true })).toBeVisible();
    await expect(page.getByText("1 untracked", { exact: true })).toBeVisible();
    await expect(page.getByText("working tree changed", { exact: true })).toBeVisible();

    await page.getByRole("tab", { name: changesSelectors.scopes.unstaged, exact: true }).click();
    await page.getByRole("button", { name: /helpers\.py/ }).click();
    await expect(page.getByText(fixture.markers.unstaged)).toBeVisible();

    await page.getByRole("tab", { name: changesSelectors.scopes.staged, exact: true }).click();
    await page.getByRole("button", { name: /staged_change\.py/ }).click();
    await expect(page.getByText(fixture.markers.staged)).toBeVisible();

    await page.getByRole("tab", { name: changesSelectors.scopes.untracked, exact: true }).click();
    await page.getByRole("button", { name: /untracked_change\.py/ }).click();
    await expect(page.getByText(fixture.markers.untracked)).toBeVisible();

    await expect(page.getByRole("heading", { name: changesSelectors.commitsHeading })).toBeVisible();
    await expect(page.getByText("seed fixture", { exact: true })).toBeVisible();

    const reviewButton = page.getByRole("button", { name: reviewSelectors.start }).first();
    await expect(reviewButton).toBeEnabled({ timeout: 30_000 });
    await reviewButton.click();
    const reviewDialog = page.getByRole("dialog", { name: reviewSelectors.dialogName });
    await expect(reviewDialog).toBeVisible();
    await expect(reviewDialog.getByText("Local provider", { exact: true })).toBeVisible();
    await expect(reviewDialog.getByText("mock/e2e-mock", { exact: true })).toBeVisible();

    const reviewConsent = reviewDialog.getByRole("checkbox");
    if ((await reviewConsent.count()) > 0) {
      await reviewConsent.check();
    }
    await reviewDialog
      .getByRole("button", { name: reviewSelectors.consentAndReview })
      .click();
    await expect(
      page.getByText(reviewSelectors.insufficient, { exact: true }),
    ).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("insufficient evidence", { exact: true })).toBeVisible();
    await expect(page.getByText("Export is available only for validated reviews.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Export Markdown" })).toBeDisabled();

    await page.goto("/assistant");
    const assistantRepo = page.getByLabel("Assistant repository");
    if ((await assistantRepo.inputValue()) !== String(repoId)) {
      await assistantRepo.selectOption(String(repoId));
    }
    await expect(page.getByText("mock/e2e-mock", { exact: true })).toBeVisible({
      timeout: 30_000,
    });

    await page
      .getByLabel(assistantSelectors.question)
      .fill("What does the add function do?");
    await page.getByRole("button", { name: assistantSelectors.review, exact: true }).click();
    const assistantDialog = page.getByRole("dialog", { name: assistantSelectors.dialogName });
    await expect(assistantDialog).toBeVisible();
    await expect(assistantDialog.getByText("Local provider", { exact: true })).toBeVisible();

    const assistantConsent = assistantDialog.getByRole("checkbox");
    if ((await assistantConsent.count()) > 0) {
      await assistantConsent.check();
    }
    await assistantDialog
      .getByRole("button", { name: assistantSelectors.consentAndSend })
      .click();
    await expect(page.getByText("Insufficient evidence", { exact: true })).toBeVisible({
      timeout: 30_000,
    });
    await expect(page.getByText(assistantSelectors.insufficient)).toBeVisible();
  });

  test("shows settings and deletes the repository", async ({ page }) => {
    await page.goto("/settings");
    await expect(page.getByText(/RepoAtlas API v0\.1\.0/)).toBeVisible();
    await expect(page.getByText(settingsSelectors.connected, { exact: true })).toBeVisible();
    await expect(page.getByText("mock / e2e-mock", { exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: settingsSelectors.aiProvider })).toBeVisible();
    await expect(page.getByRole("heading", { name: settingsSelectors.indexing })).toBeVisible();
    await expect(page.getByRole("heading", { name: settingsSelectors.privacy })).toBeVisible();
    await expect(page.getByRole("heading", { name: settingsSelectors.limitations })).toBeVisible();
    await expect(page.getByTestId("settings-repository-name")).toHaveText(fixture.name);

    // Rendered text + common value/attribute surfaces; this is not a complete DOM scan.
    const renderedValues = await collectRenderedValues(page);
    expect(renderedValues).not.toMatch(/sk-[A-Za-z0-9]{20,}/);
    expect(renderedValues).not.toMatch(/BEGIN [A-Z ]*PRIVATE KEY/);
    expect(renderedValues).not.toMatch(/ghp_[A-Za-z0-9]{20,}/);

    await page.goto("/repositories");
    await page
      .getByRole("button", { name: new RegExp(`remove ${fixture.name}`, "i") })
      .click();
    await page.getByRole("button", { name: "Confirm", exact: true }).click();
    await expect(page.getByText("No repositories registered")).toBeVisible();

    await page.goto("/");
    await expect(page.getByText("No repositories yet")).toBeVisible();
  });
});
