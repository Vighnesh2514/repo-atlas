import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TestImpactView } from "@/components/tests/test-impact-view";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

const replace = vi.fn();
let search = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn() }),
  useSearchParams: () => search,
}));

function testItem(overrides: Record<string, unknown> = {}) {
  return {
    id: "t1:1:p",
    file_id: 1,
    path: "tests/test_calc.py",
    name: "test_total",
    qualname: "test_total",
    framework: "pytest",
    confidence: "verified",
    reason: "pytest naming convention: test_* function",
    start_line: 3,
    end_line: 4,
    parent: null,
    discovery: "test",
    direct_function_count: 1,
    function_count: 2,
    unresolved_calls: 0,
    ...overrides,
  };
}

function functionItem(overrides: Record<string, unknown> = {}) {
  return {
    id: 10,
    file_id: 2,
    file_path: "lib/calc.py",
    name: "calculate_total",
    qualname: "calculate_total",
    kind: "function",
    start_line: 3,
    end_line: 4,
    is_exported: false,
    visibility: "public",
    is_test_file: false,
    ...overrides,
  };
}

function risk(overrides: Record<string, unknown> = {}) {
  return {
    level: "MEDIUM",
    factors: ["3 resolved direct caller(s)", "2 potentially affected test(s)"],
    explanation:
      "MEDIUM potential change risk based on 3 direct caller(s), 4 transitive caller(s), and 2 detected test(s).",
    direct_test_count: 1,
    affected_test_count: 2,
    covered: true,
    ...overrides,
  };
}

function relation(overrides: Record<string, unknown> = {}) {
  return {
    ...testItem(),
    depth: 1,
    direct: true,
    chain: ["tests/test_calc.py:test_total", "lib/calc.py:calculate_total"],
    call_sites: [{ line: 4, col: 5, callee: "calculate_total", kind: "resolved_call" }],
    affected_by: ["calculate_total"],
    minimum_depth: 1,
    ...overrides,
  };
}

function routes() {
  return [
    (url: string, init?: RequestInit) => {
      if (url.endsWith("/api/v1/repos") && !init?.method) {
        return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
      }
      if (url.includes("/tests/git-impact")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          git: { branch: "main" },
          freshness: { state: "current" },
          changed_files: [{ path: "lib/calc.py" }],
          functions: [
            {
              function: functionItem(),
              risk: risk(),
              impact: {
                direct_tests: [relation()],
                transitive_tests: [],
                covered: true,
                direct_count: 1,
                transitive_count: 0,
              },
            },
          ],
          changed_functions: [
            {
              path: "lib/calc.py",
              change: "modified",
              name: "calculate_total",
              qualname: "calculate_total",
              start_line: 3,
              end_line: 4,
              symbol_id: 10,
              risk: risk(),
              affected_test_ids: ["t1:1:p"],
            },
            {
              path: "lib/calc.py",
              change: "modified",
              name: "unused",
              qualname: "unused",
              start_line: 8,
              end_line: 9,
              symbol_id: 11,
              risk: risk({
                level: "LOW",
                factors: ["No potentially affected tests were detected"],
                explanation: "No detected tests.",
                direct_test_count: 0,
                affected_test_count: 0,
                covered: false,
              }),
              affected_test_ids: [],
            },
          ],
          tests: [relation()],
          uncovered_functions: [
            functionItem({ id: 11, name: "unused", qualname: "unused" }),
          ],
          summary: {
            function_count: 2,
            affected_test_count: 1,
            direct_test_count: 1,
            uncovered_function_count: 1,
            overall_risk: "MEDIUM",
            partial: false,
            changed_function_count: 2,
          },
          limitations: ["Tests were not executed."],
        });
      }
      if (url.includes("/functions/10/tests")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          function: functionItem(),
          total: 1,
          limit: 100,
          offset: 0,
          risk: risk(),
          tests: [relation()],
        });
      }
      if (url.includes("/functions?")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          total: 1,
          limit: 100,
          offset: 0,
          functions: [
            {
              ...functionItem(),
              outgoing_calls: 1,
              incoming_calls: 3,
              unresolved_calls: 0,
            },
          ],
        });
      }
      if (url.includes("/tests?")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          total: 1,
          limit: 100,
          offset: 0,
          truncated: false,
          tests: [testItem()],
        });
      }
      if (url.includes("/tests/t1")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          test: testItem(),
          functions: [
            { ...functionItem(), depth: 1, direct: true, chain: ["tests/test_calc.py:test_total", "lib/calc.py:calculate_total"], call_sites: [] },
            { ...functionItem({ id: 12, name: "apply_discount", qualname: "apply_discount" }), depth: 2, direct: false, chain: ["tests/test_calc.py:test_total", "lib/calc.py:calculate_total", "lib/calc.py:apply_discount"], call_sites: [] },
          ],
        });
      }
      return undefined;
    },
  ];
}

describe("TestImpactView", () => {
  afterEach(() => {
    search = new URLSearchParams();
    replace.mockReset();
    vi.unstubAllGlobals();
  });

  it("shows discovered tests and their direct/transitive functions", async () => {
    installFetch(routes());
    render(<TestImpactView />);

    await userEvent.click(await screen.findByRole("button", { name: /open test test_total/i }));

    expect(await screen.findByRole("heading", { name: "test_total" })).toBeInTheDocument();
    expect(screen.getByText(/pytest naming convention/i)).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: /directly exercised functions/i })).toBeInTheDocument(),
    );
    expect(screen.getByText("calculate_total")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /transitively reached functions/i })).toBeInTheDocument();
    expect(screen.getByText("apply_discount")).toBeInTheDocument();
    expect(screen.getAllByText(/tests\/test_calc\.py:test_total/).length).toBeGreaterThan(0);
  });

  it("shows risk and affected tests for a selected function", async () => {
    search = new URLSearchParams("repo=1&mode=functions&function=10");
    installFetch(routes());
    render(<TestImpactView />);

    expect(await screen.findByRole("heading", { name: "Change risk" })).toBeInTheDocument();
    expect(screen.getByText("MEDIUM")).toBeInTheDocument();
    expect(screen.getByText(/potential change risk/i)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /potentially affected tests/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /open test test_total/i })).toBeInTheDocument();
  });

  it("analyzes Git changes, uncovered functions and overall risk", async () => {
    search = new URLSearchParams("repo=1&mode=git");
    installFetch(routes());
    render(<TestImpactView />);

    await userEvent.click(await screen.findByRole("button", { name: /analyze changes/i }));

    expect(await screen.findByRole("heading", { name: /overall change risk/i })).toBeInTheDocument();
    expect(screen.getByText(/1 changed function\(s\) have no detected tests/i)).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Changed functions" }),
    ).toBeInTheDocument();
    expect(screen.getByText("unused")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /changed functions without detected tests/i })).toBeInTheDocument();
    expect(screen.getByText("Tests were not executed.")).toBeInTheDocument();
  });

  it("renders an empty discovery state", async () => {
    installFetch([
      (url: string, init?: RequestInit) =>
        url.endsWith("/api/v1/repos") && !init?.method
          ? jsonResponse({ repositories: [repositoryFixture()], total: 1 })
          : url.includes("/tests?")
            ? jsonResponse({
                repo_id: 1,
                generation: 1,
                total: 0,
                limit: 100,
                offset: 0,
                truncated: false,
                tests: [],
              })
            : undefined,
    ]);
    render(<TestImpactView />);

    expect(await screen.findByText(/no tests were discovered/i)).toBeInTheDocument();
  });

  it("shows a discovery error without inventing tests", async () => {
    installFetch([
      (url: string, init?: RequestInit) =>
        url.endsWith("/api/v1/repos") && !init?.method
          ? jsonResponse({ repositories: [repositoryFixture()], total: 1 })
          : url.includes("/tests?")
            ? Promise.resolve(
                jsonResponse(
                  { error: { code: "boom", message: "Discovery failed." } },
                  500,
                ),
              )
            : undefined,
    ]);
    render(<TestImpactView />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/discovery failed/i);
  });

  it("exposes accessible tabs and search controls", async () => {
    installFetch(routes());
    render(<TestImpactView />);

    expect(await screen.findByRole("tablist", { name: /test impact mode/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Tests" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByLabelText(/search tests/i)).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Function impact" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Git changes" })).toBeInTheDocument();
  });
});
