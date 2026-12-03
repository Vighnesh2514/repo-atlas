import { test, expect } from "../fixtures/test";
import { getScanRun, listRepositories } from "../support/api";

/**
 * Browser-level scan cancellation coverage.
 *
 * The first test runs against the real backend and database. The only test
 * affordance is a header that asks the backend for an interruptible pause
 * before discovery; it is ignored unless REPO_ATLAS_ENV=test and the scan still
 * answers the real cancellation endpoint. The second test pins the frontend
 * behaviour for the publication race, where cancellation is no longer possible.
 */
test.describe("scan cancellation", () => {
  test("shows live progress and cancels a running scan without touching the index", async ({
    page,
    repoFactory,
    api,
  }) => {
    const { repository } = await repoFactory.create();
    const before = (await listRepositories(api)).find((item) => item.id === repository.id);
    expect(before).toBeDefined();

    await page.route(`**/api/v1/repos/${repository.id}/index`, async (route) => {
      if (route.request().method() === "POST") {
        const url = new URL(route.request().url());
        url.searchParams.set("test_delay_ms", "5000");
        await route.continue({ url: url.toString() });
        return;
      }
      await route.continue();
    });

    await page.goto("/repositories");
    await page.getByRole("button", { name: "Rescan", exact: true }).click();

    const progress = page.getByRole("progressbar");
    await expect(progress).toBeVisible({ timeout: 30_000 });
    await expect(progress).toHaveAttribute(
      "aria-label",
      /discovering repository files/i,
    );

    await page.getByRole("button", { name: "Cancel scan", exact: true }).click();
    await expect(page.getByRole("button", { name: /cancelling/i })).toBeDisabled();
    await expect(
      page.getByText("Scan cancelled. The previously published index is still available."),
    ).toBeVisible({ timeout: 30_000 });

    const run = await getScanRun(api, repository.id);
    expect(run?.status).toBe("cancelled");
    const after = (await listRepositories(api)).find((item) => item.id === repository.id);
    expect(after?.status).toBe("ready");
    expect(after?.index_generation).toBe(before?.index_generation);
    expect(after?.file_count).toBe(before?.file_count);

    // Late reloads reconstruct the terminal state without offering cancel.
    await page.reload();
    await expect(
      page.getByText("Scan cancelled. The previously published index is still available."),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Cancel scan" })).toHaveCount(0);
  });

  test("keeps polling when cancellation arrives after publication started", async ({
    page,
    repoFactory,
  }) => {
    const { repository } = await repoFactory.create({ scan: false });
    let statusPolls = 0;

    await page.route("**/api/v1/repos", async (route) => {
      if (route.request().method() !== "GET") {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          repositories: [
            {
              ...repository,
              file_count: 0,
              directory_count: 0,
              symbol_count: 0,
              import_count: 0,
              dependency_count: 0,
              supported_file_count: 0,
              total_size_bytes: 0,
              last_indexed_at: null,
            },
          ],
          total: 1,
        }),
      });
    });

    await page.route(`**/api/v1/repos/${repository.id}/index`, async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({
          status: 202,
          contentType: "application/json",
          body: JSON.stringify({ run_id: 77, status: "queued" }),
        });
        return;
      }
      statusPolls += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          run: {
            id: 77,
            repo_id: repository.id,
            status: statusPolls >= 3 ? "completed" : "running",
            trigger: "manual",
            started_at: null,
            finished_at: null,
            files_seen: 1,
            files_indexed: 1,
            directories_seen: 0,
            skipped_directories: 0,
            skipped_files: 0,
            truncated: false,
            error_message: null,
            files_parsed: 1,
            files_parse_failed: 0,
            symbols_extracted: 1,
            imports_extracted: 0,
            dependencies_resolved: 0,
          },
        }),
      });
    });

    await page.route(`**/api/v1/repos/${repository.id}/scan/cancel`, async (route) => {
      await route.fulfill({
        status: 409,
        contentType: "application/json",
        body: JSON.stringify({
          error: {
            code: "scan_cancellation_too_late",
            message: "Publication has started; the scan will finish atomically.",
          },
        }),
      });
    });

    await page.goto("/repositories");
    await page.getByRole("button", { name: /^(scan|rescan)$/i }).click();
    await page.getByRole("button", { name: "Cancel scan", exact: true }).click();

    await expect(
      page.getByRole("alert").filter({ hasText: /can no longer be cancelled/i }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Cancel scan" })).toHaveCount(0, {
      timeout: 30_000,
    });
    expect(statusPolls).toBeGreaterThanOrEqual(3);
  });
});
