import { writeFileSync } from "node:fs";
import path from "node:path";

import { test, expect } from "../fixtures/test";
import { startScan, waitForScan } from "../support/api";

test.describe("function call graph", () => {
  test("explores callers, callees, source locations, unresolved calls and impact", async ({
    page,
    repoFactory,
    api,
  }) => {
    const { fixture, repository } = await repoFactory.create();
    writeFileSync(
      path.join(fixture.path, "src", "dynamic_calls.py"),
      "def invoke(obj):\n    return obj.unknown_target()\n",
    );
    await startScan(api, repository.id);
    const run = await waitForScan(api, repository.id);
    expect(run.status).toBe("completed");

    await page.goto(`/functions?repo=${repository.id}`);
    await expect(page.getByRole("heading", { name: "Function Graph" })).toBeVisible();

    // Python cross-file call: helpers.add is called by core.Service.run.
    const addButton = page.getByRole("button", { name: /^add\b/ }).first();
    await expect(addButton).toBeVisible({ timeout: 30_000 });
    await addButton.click();
    await expect(page.getByRole("heading", { name: "Callers" })).toBeVisible();
    await expect(page.getByText(/core\.py:\d+/).first()).toBeVisible();

    // Callee navigation: TS greet -> formatName.
    const greetButton = page.getByRole("button", { name: /^greet\b/ }).first();
    await expect(greetButton).toBeVisible();
    await greetButton.click();
    await expect(page.getByRole("heading", { name: "Callees" })).toBeVisible();
    const formatButton = page.getByRole("button", { name: /open formatName/i }).first();
    await expect(formatButton).toBeVisible();
    await formatButton.click();
    await expect(page).toHaveURL(/symbol=\d+/);
    await expect(page.getByRole("heading", { name: "Callers" })).toBeVisible();
    await expect(page.getByRole("button", { name: /open greet/i }).first()).toBeVisible();

    // The source link points at the selected function.
    await expect(page.getByRole("link", { name: /open source/i })).toHaveAttribute(
      "href",
      /\/explorer\?repo=\d+&path=.*&line=\d+/,
    );

    // Unresolved dynamic calls are preserved and clearly separated.
    const invokeButton = page.getByRole("button", { name: /^invoke\b/ }).first();
    await expect(invokeButton).toBeVisible();
    await invokeButton.click();
    await expect(page.getByRole("heading", { name: /unresolved calls/i })).toBeVisible();
    await expect(page.getByText("obj.unknown_target")).toBeVisible();
    await expect(page.getByText(/cannot be established statically/i)).toBeVisible();
    await expect(page.getByRole("heading", { name: "Callees" })).toBeVisible();

    // Call impact is launched explicitly and distinguishes direct callers.
    await addButton.click();
    await page.getByRole("button", { name: /analyze call impact/i }).click();
    await expect(page.getByRole("heading", { name: "Call impact" })).toBeVisible({
      timeout: 30_000,
    });
    await expect(page.getByRole("heading", { name: /direct callers/i })).toBeVisible();
    await expect(page.getByText(/static potential impact/i)).toBeVisible();
    await expect(page.getByText(/directly calls add/i).first()).toBeVisible();
  });
});
