import { writeFileSync } from "node:fs";
import path from "node:path";

import { test, expect } from "../fixtures/test";
import { startScan, waitForScan } from "../support/api";

test.describe("test impact", () => {
  test("discovers tests, maps functions, analyzes Git changes and shows uncovered risk", async ({
    page,
    repoFactory,
    api,
  }) => {
    const { fixture, repository } = await repoFactory.create({ scan: false });
    writeFileSync(
      path.join(fixture.path, "src", "calc.py"),
      [
        "def apply_discount(value):",
        "    return value",
        "",
        "def calculate_total(value):",
        "    return apply_discount(value)",
        "",
        "def unused(value):",
        "    return value",
        "",
      ].join("\n"),
    );
    writeFileSync(
      path.join(fixture.path, "tests", "test_calc.py"),
      [
        "from src.calc import apply_discount, calculate_total",
        "",
        "def test_total():",
        "    assert calculate_total(2) == 2",
        "",
        "def test_discount():",
        "    assert apply_discount(2) == 2",
        "",
      ].join("\n"),
    );
    await startScan(api, repository.id);
    expect((await waitForScan(api, repository.id)).status).toBe("completed");

    await page.goto(`/tests?repo=${repository.id}`);
    await expect(page.getByRole("heading", { name: "Test Impact" })).toBeVisible();
    await expect(page.getByRole("button", { name: /open test test_total/i })).toBeVisible({
      timeout: 30_000,
    });

    // Test details -> directly and transitively exercised production functions.
    await page.getByRole("button", { name: /open test test_total/i }).click();
    await expect(page.getByRole("heading", { name: "test_total" })).toBeVisible();
    await expect(page.getByRole("heading", { name: /directly exercised functions/i })).toBeVisible();
    await expect(page.getByText("calculate_total").first()).toBeVisible();
    await expect(
      page.getByRole("heading", { name: /transitively reached functions/i }),
    ).toBeVisible();
    await expect(page.getByText("apply_discount").first()).toBeVisible();
    await expect(page.getByText(/test_total.*calculate_total/).first()).toBeVisible();

    // Function impact: risk + affected tests.
    await page.getByRole("tab", { name: "Function impact" }).click();
    await page.getByLabel(/search functions for test impact/i).fill("calculate_total");
    await page.getByRole("button", { name: /calculate_total/i }).first().click();
    await expect(page.getByRole("heading", { name: "Change risk" })).toBeVisible({
      timeout: 30_000,
    });
    await expect(
      page.getByText("Deterministic static signal, not a defect probability."),
    ).toBeVisible();
    await expect(page.getByRole("heading", { name: /potentially affected tests/i })).toBeVisible();
    await expect(page.getByRole("button", { name: /open test test_total/i })).toBeVisible();

    // Simulate a Git change: modify a function and add an uncovered one.
    writeFileSync(
      path.join(fixture.path, "src", "calc.py"),
      [
        "def apply_discount(value):",
        "    return value",
        "",
        "def calculate_total(value):",
        "    return apply_discount(value) + 1",
        "",
        "def new_unused(value):",
        "    return value",
        "",
      ].join("\n"),
    );

    await startScan(api, repository.id);
    expect((await waitForScan(api, repository.id)).status).toBe("completed");

    await page.getByRole("tab", { name: "Git changes" }).click();
    await page.getByRole("button", { name: /analyze changes/i }).click();
    await expect(page.getByRole("heading", { name: /overall change risk/i })).toBeVisible({
      timeout: 45_000,
    });
    await expect(
      page.getByRole("heading", { name: "Changed functions", exact: true }),
    ).toBeVisible();
    await expect(page.getByText("calculate_total").first()).toBeVisible();
    await expect(page.getByText("new_unused").first()).toBeVisible();
    await expect(
      page.getByRole("heading", { name: /changed functions without detected tests/i }),
    ).toBeVisible();
    await expect(page.getByRole("heading", { name: /prioritized tests/i })).toBeVisible();
    await expect(page.getByRole("button", { name: /open test test_total/i })).toBeVisible();
    await expect(page.getByText(/tests were not executed/i)).toBeVisible();
  });
});
