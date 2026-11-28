import { test, expect } from "../fixtures/test";
import { settingsSelectors } from "../support/selectors";
import { collectRenderedValues } from "../support/secret-surface";

test.describe("settings", () => {
  test("shows backend, AI, indexing, privacy and limitation status", async ({
    page,
    repoFactory,
  }) => {
    const { repository } = await repoFactory.create();
    await page.goto("/settings");

    await expect(page.getByText(/RepoAtlas API v0\.1\.0/)).toBeVisible();
    await expect(page.getByText(settingsSelectors.connected, { exact: true })).toBeVisible();

    const aiRepository = page.getByLabel("AI repository");
    if ((await aiRepository.count()) > 0) {
      await aiRepository.selectOption(String(repository.id));
    }

    await expect(page.getByText("mock / e2e-mock", { exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: settingsSelectors.aiProvider })).toBeVisible();
    await expect(page.getByRole("heading", { name: settingsSelectors.indexing })).toBeVisible();
    await expect(page.getByRole("heading", { name: settingsSelectors.privacy })).toBeVisible();
    await expect(page.getByRole("heading", { name: settingsSelectors.limitations })).toBeVisible();
    await expect(page.getByTestId("settings-repository-name")).toHaveText(repository.name);
    await expect(page.getByText(/Repository indexing, parsing and dependency analysis run locally/)).toBeVisible();
  });

  test("shows a simulated backend-offline state from browser route failures", async ({
    page,
  }) => {
    // This is a controlled browser-level simulation, not a real process kill.
    await page.route("**/api/v1/health", (route) => route.abort("failed"));
    await page.route("**/api/v1/repos*", (route) => route.abort("failed"));
    await page.goto("/settings");

    await expect(page.getByRole("heading", { name: "Backend connection" })).toBeVisible();
    await expect(page.getByText(settingsSelectors.unavailable, { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: /retry connection/i })).toBeVisible();
  });

  test("never displays API keys or secret-looking values in rendered surfaces", async ({ page, repoFactory }) => {
    await repoFactory.create();
    await page.goto("/settings");
    await expect(page.getByRole("heading", { name: settingsSelectors.privacy })).toBeVisible();

    // Rendered text plus common value/attribute surfaces; not a complete DOM scan.
    const renderedValues = await collectRenderedValues(page);
    expect(renderedValues).not.toMatch(/sk-[A-Za-z0-9]{20,}/);
    expect(renderedValues).not.toMatch(/ghp_[A-Za-z0-9]{20,}/);
    expect(renderedValues).not.toMatch(/BEGIN [A-Z ]*PRIVATE KEY/);
    expect(renderedValues).not.toContain("REPO_ATLAS_AI_API_KEY");
    expect(renderedValues).not.toContain("not-a-real-secret");
  });
});
