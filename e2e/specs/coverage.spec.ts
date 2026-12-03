import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { test, expect } from "../fixtures/test";
import { startScan, waitForScan } from "../support/api";

const COVERAGE_XML = `<?xml version="1.0" ?>
<coverage line-rate="0.5">
  <packages>
    <package name="pkg">
      <classes>
        <class filename="pkg/calc.py">
          <lines>
            <line number="1" hits="1" />
            <line number="2" hits="1" />
            <line number="4" hits="1" />
            <line number="5" hits="0" />
            <line number="7" hits="0" />
            <line number="8" hits="0" />
          </lines>
        </class>
        <class filename="pkg/missing.py">
          <lines><line number="1" hits="1" /></lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
`;

test.describe("coverage evidence", () => {
  test("imports, maps, shows stale evidence and coverage-aware Git impact", async ({
    page,
    repoFactory,
    api,
  }) => {
    const { fixture, repository } = await repoFactory.create({ scan: false });
    mkdirSync(path.join(fixture.path, "pkg"), { recursive: true });
    writeFileSync(
      path.join(fixture.path, "pkg", "calc.py"),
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
      "from pkg.calc import calculate_total\n\ndef test_total():\n    assert calculate_total(2) == 2\n",
    );
    await startScan(api, repository.id);
    expect((await waitForScan(api, repository.id)).status).toBe("completed");

    await page.goto(`/coverage?repo=${repository.id}`);
    await expect(page.getByRole("heading", { name: "Coverage Evidence" })).toBeVisible();

    await page.getByLabel(/coverage file/i).setInputFiles({
      name: "coverage.xml",
      mimeType: "application/xml",
      buffer: Buffer.from(COVERAGE_XML, "utf8"),
    });
    await page.getByRole("button", { name: /validate & preview/i }).click();
    await expect(page.getByText(/1 matched/i).first()).toBeVisible();
    await expect(page.getByText(/1 unmatched/i).first()).toBeVisible();

    await page.getByRole("button", { name: /confirm import/i }).click();
    await expect(page.getByText(/imported 1 matched/i)).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole("heading", { name: "Repository coverage" })).toBeVisible();
    await expect(page.getByText(/PARTIALLY MATCHED/i).first()).toBeVisible();

    await page.getByRole("button", { name: /pkg\/calc\.py/i }).click();
    await expect(page.getByRole("heading", { name: "Function coverage" })).toBeVisible();
    await page.getByRole("button", { name: /calculate_total/i }).click();
    await expect(page.getByText("Runtime observed").first()).toBeVisible();
    await expect(page.getByText("Static potential", { exact: true })).toBeVisible();
    await expect(page.getByText("test_total")).toBeVisible();
    await expect(
      page.getByText(/aggregate line coverage does not identify/i).first(),
    ).toBeVisible();

    // Change the source and re-index: evidence must become stale, not silently current.
    writeFileSync(
      path.join(fixture.path, "pkg", "calc.py"),
      [
        "def apply_discount(value):",
        "    return value",
        "",
        "def calculate_total(value):",
        "    return apply_discount(value) + 1",
        "",
        "def unused(value):",
        "    return value",
        "",
      ].join("\n"),
    );
    await startScan(api, repository.id);
    expect((await waitForScan(api, repository.id)).status).toBe("completed");
    await page.reload();
    await expect(page.getByText(/STALE/i).first()).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText(/generation|changed after|revision/i).first()).toBeVisible();

    await page.getByRole("button", { name: /coverage-aware git impact/i }).click();
    await expect(
      page.getByRole("heading", { name: "Coverage-aware Git impact" }),
    ).toBeVisible({ timeout: 45_000 });
    await expect(page.getByText("calculate_total").first()).toBeVisible();

    // Existing workspaces remain reachable.
    await page.goto(`/tests?repo=${repository.id}`);
    await expect(page.getByRole("heading", { name: "Test Impact" })).toBeVisible();
    await page.goto(`/functions?repo=${repository.id}`);
    await expect(page.getByRole("heading", { name: "Function Graph" })).toBeVisible();
  });
});
