import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CoverageView } from "@/components/coverage/coverage-view";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

const replace = vi.fn();
let search = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace, push: vi.fn() }),
  useSearchParams: () => search,
}));

function report(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    repo_id: 1,
    format: "coverage_xml",
    source_name: "coverage.xml",
    revision: "abc1234",
    report_timestamp: null,
    imported_at: "2026-12-03T10:00:00.000Z",
    index_generation: 1,
    is_active: true,
    matched_files: 1,
    unmatched_files: 0,
    executable_lines: 6,
    covered_lines: 3,
    uncovered_lines: 3,
    branch_covered: 1,
    branch_total: 2,
    line_rate: 0.5,
    summary: {},
    warnings: [],
    freshness: {
      status: "CURRENT",
      reasons: ["Revision, generation and matched file hashes agree."],
      report_generation: 1,
      current_generation: 1,
      revision: "abc1234",
      current_revision: "abc1234",
      matched_files: 1,
      unmatched_files: 0,
      stale_files: [],
      stale_file_count: 0,
    },
    ...overrides,
  };
}

function file(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    report_id: 1,
    file_id: 5,
    path: "pkg/calc.py",
    matched: true,
    status: "PARTIALLY_COVERED",
    executable_lines: 6,
    covered_lines: 3,
    uncovered_lines: 3,
    line_rate: 0.5,
    branch_covered: 1,
    branch_total: 2,
    warnings: [],
    ...overrides,
  };
}

function coverageFunction(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    symbol_id: 10,
    path: "pkg/calc.py",
    name: "calculate_total",
    qualname: "calculate_total",
    kind: "function",
    start_line: 4,
    end_line: 5,
    status: "PARTIALLY_COVERED",
    executable_lines: 2,
    covered_lines: 1,
    uncovered_lines: 1,
    line_rate: 0.5,
    mapping_confidence: "verified",
    warnings: [],
    ...overrides,
  };
}

function routes(overrides: { reports?: unknown[]; preview?: unknown; importBody?: unknown } = {}) {
  return [
    (url: string, init?: RequestInit) => {
      if (url.endsWith("/api/v1/repos") && !init?.method) {
        return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
      }
      if (url.includes("/coverage/preview")) {
        return jsonResponse(
          overrides.preview ?? {
            repo_id: 1,
            generation: 1,
            format: "coverage_xml",
            revision: null,
            report_timestamp: null,
            summary: {
              file_count: 2,
              matched_files: 1,
              unmatched_files: 1,
              executable_lines: 6,
              covered_lines: 3,
              uncovered_lines: 3,
              line_rate: 0.5,
              branch_covered: 1,
              branch_total: 2,
            },
            matched_files: [{ path: "pkg/calc.py" }],
            unmatched_files: [{ path: "pkg/missing.py" }],
            truncated: false,
            warnings: ["Coverage path does not match an indexed file."],
          },
        );
      }
      if (url.includes("/coverage/import")) {
        return jsonResponse(overrides.importBody ?? report());
      }
      if (url.includes("/coverage/git-impact")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          functions: [],
          tests: [],
          uncovered_functions: [],
          summary: { overall_risk: "MEDIUM" },
          limitations: ["Aggregate evidence."],
          report: report(),
          changed_functions: [
            {
              path: "pkg/calc.py",
              qualname: "calculate_total",
              start_line: 4,
              change: "modified",
              coverage: coverageFunction(),
            },
          ],
        });
      }
      if (url.includes("/coverage/functions/10")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          report: report(),
          function: {
            id: 10,
            name: "calculate_total",
            qualname: "calculate_total",
            kind: "function",
            file_id: 5,
            path: "pkg/calc.py",
            start_line: 4,
            end_line: 5,
          },
          coverage: { ...coverageFunction(), freshness: report().freshness },
          coverage_status: "PARTIALLY_COVERED",
          static_tests: [
            {
              id: "t1:3:p",
              name: "test_total",
              path: "tests/test_calc.py",
              start_line: 3,
              depth: 1,
              direct: true,
              chain: ["tests/test_calc.py:test_total", "pkg/calc.py:calculate_total"],
            },
          ],
          limitations: [
            "Aggregate line coverage does not identify which individual test executed a function.",
          ],
        });
      }
      if (url.includes("/coverage/files/5")) {
        return jsonResponse({
          repo_id: 1,
          report_id: 1,
          file: file(),
          lines: [
            { line: 1, hits: 1, covered: true },
            { line: 2, hits: 1, covered: true },
            { line: 5, hits: 0, covered: false },
          ],
          lines_truncated: false,
          functions: [coverageFunction()],
        });
      }
      if (url.includes("/coverage/files?")) {
        return jsonResponse({
          repo_id: 1,
          report_id: 1,
          total: 1,
          limit: 100,
          offset: 0,
          files: [file()],
        });
      }
      if (url.includes("/coverage/summary")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          report: report(),
          file_records: 1,
          function_records: 1,
        });
      }
      if (url.includes("/coverage")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          reports: overrides.reports ?? [report()],
          active_report_id: overrides.reports?.length === 0 ? null : 1,
        });
      }
      return undefined;
    },
  ];
}

describe("CoverageView", () => {
  afterEach(() => {
    search = new URLSearchParams();
    replace.mockReset();
    vi.unstubAllGlobals();
  });

  it("shows an empty import state when no reports exist", async () => {
    installFetch(routes({ reports: [] }));
    render(<CoverageView />);

    expect(await screen.findByText(/no coverage report has been imported/i)).toBeInTheDocument();
    expect(screen.getByText(/no coverage evidence yet/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/coverage file/i)).toBeInTheDocument();
  });

  it("previews and confirms an imported report", async () => {
    installFetch(routes());
    render(<CoverageView />);

    const input = await screen.findByLabelText(/coverage file/i);
    const upload = new File(["<coverage/>"], "coverage.xml", { type: "application/xml" });
    await userEvent.upload(input, upload);
    await userEvent.click(screen.getByRole("button", { name: /validate & preview/i }));

    expect((await screen.findAllByText(/1 matched/i)).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/1 unmatched/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/does not match an indexed file/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /confirm import/i }));
    expect(await screen.findByText(/imported 1 matched/i)).toBeInTheDocument();
  });

  it("shows repository coverage, file functions, runtime evidence and static tests", async () => {
    installFetch(routes());
    render(<CoverageView />);

    expect(await screen.findByText("Repository coverage")).toBeInTheDocument();
    expect(screen.getAllByText("50.0%").length).toBeGreaterThan(0);
    expect((await screen.findAllByText(/pkg\/calc\.py/)).length).toBeGreaterThan(0);

    await userEvent.click(screen.getByRole("button", { name: /pkg\/calc\.py/i }));
    expect(await screen.findByText("Function coverage")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /calculate_total/i }));

    expect((await screen.findAllByText("Runtime observed")).length).toBeGreaterThan(0);
    expect(screen.getByText("Static potential")).toBeInTheDocument();
    expect(screen.getByText("test_total")).toBeInTheDocument();
    expect(screen.getByText(/aggregate line coverage does not identify/i)).toBeInTheDocument();
  });

  it("shows stale freshness and mapping warnings", async () => {
    installFetch(
      routes({
        reports: [
          report({
            freshness: {
              ...report().freshness,
              status: "STALE",
              reasons: ["The report revision differs from the current Git HEAD."],
            },
          }),
        ],
      }),
    );
    render(<CoverageView />);

    expect(await screen.findByText(/differs from the current Git HEAD/i)).toBeInTheDocument();
  });

  it("rejects an invalid preview without importing", async () => {
    installFetch([
      (url: string, init?: RequestInit) =>
        url.endsWith("/api/v1/repos") && !init?.method
          ? jsonResponse({ repositories: [repositoryFixture()], total: 1 })
          : url.includes("/coverage/preview")
            ? Promise.resolve(
                jsonResponse(
                  {
                    error: {
                      code: "invalid_coverage_report",
                      message: "Coverage XML is malformed.",
                    },
                  },
                  400,
                ),
              )
            : url.includes("/coverage")
              ? jsonResponse({
                  repo_id: 1,
                  generation: 1,
                  reports: [],
                  active_report_id: null,
                })
              : undefined,
    ]);
    render(<CoverageView />);

    await userEvent.upload(
      await screen.findByLabelText(/coverage file/i),
      new File(["broken"], "bad.xml", { type: "application/xml" }),
    );
    await userEvent.click(screen.getByRole("button", { name: /validate & preview/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/coverage xml is malformed/i);
    expect(screen.queryByRole("button", { name: /confirm import/i })).toBeDisabled();
  });

  it("shows coverage-aware Git impact", async () => {
    installFetch(routes());
    render(<CoverageView />);

    await userEvent.click(await screen.findByRole("button", { name: /coverage-aware git impact/i }));
    expect(await screen.findByRole("heading", { name: "Coverage-aware Git impact" })).toBeInTheDocument();
    expect(screen.getAllByText("calculate_total").length).toBeGreaterThan(0);
    expect(screen.getByText(/aggregate evidence/i)).toBeInTheDocument();
  });

  it("provides accessible import and filter labels", async () => {
    installFetch(routes());
    render(<CoverageView />);

    expect(await screen.findByLabelText(/coverage file/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/^format$/i)).toBeInTheDocument();
    expect(await screen.findByLabelText(/search coverage files/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/coverage file status/i)).toBeInTheDocument();
  });
});
