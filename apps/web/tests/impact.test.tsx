import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ImpactView } from "@/components/impact/impact-view";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";
import { resetFlowControls } from "./react-flow-mock";

const nav = vi.hoisted(() => ({
  params: new URLSearchParams("repo=1&path=core.py"),
  replace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => nav.params,
  useRouter: () => ({ replace: nav.replace }),
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: { href: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

vi.mock("@xyflow/react", () => import("./react-flow-mock"));

function node(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    name: "core.py",
    path: "core.py",
    dir_path: "",
    extension: ".py",
    language: "python",
    symbol_count: 2,
    import_count: 0,
    parse_status: "ok",
    size_bytes: 120,
    external_imports: 0,
    unresolved_imports: 0,
    ambiguous_imports: 0,
    in_degree: 2,
    out_degree: 0,
    is_isolated: false,
    ...overrides,
  };
}

const DECLARATION = {
  module: "core",
  imported_name: "calculate",
  alias: null,
  import_type: "named",
  kind: "imports",
  is_type_only: false,
  line: 1,
  status: "resolved",
  confidence: "verified",
  resolution: "python_module",
  reason: "Resolved to core.py.",
};

const SEED = {
  ...node(),
  depth: 0,
  direct: false,
  is_test: false,
  score: 0,
  score_factors: [],
  dependency_chain: ["core.py"],
  dependency_target: null,
  dependency_imports: [],
  imported_names: [],
  symbol_match: false,
  symbol_match_ambiguous: false,
  symbol_match_reason: null,
  relationship: "selected_file",
  test_reasons: [],
  in_cycle: false,
};

const DIRECT = {
  ...node({
    id: 2,
    name: "a.py",
    path: "a.py",
    symbol_count: 1,
    in_degree: 1,
    out_degree: 1,
  }),
  depth: 1,
  direct: true,
  is_test: false,
  score: 86,
  score_factors: ["Direct dependent (+70)", "1 named import (+4)", "Verified import resolution (+5)"],
  dependency_chain: ["core.py", "a.py"],
  dependency_target: "core.py",
  dependency_imports: [DECLARATION],
  imported_names: ["calculate"],
  symbol_match: true,
  symbol_match_ambiguous: false,
  symbol_match_reason: "Import declaration name matches the selected symbol",
  relationship: "direct_symbol_name_import",
  test_reasons: [],
  in_cycle: false,
};

const DIRECT_TEST = {
  ...node({
    id: 4,
    name: "test_core.py",
    path: "tests/test_core.py",
    dir_path: "tests",
    symbol_count: 1,
    in_degree: 0,
    out_degree: 1,
  }),
  depth: 1,
  direct: true,
  is_test: true,
  score: 89,
  score_factors: ["Direct dependent (+70)", "Test path or filename heuristic (+10)"],
  dependency_chain: ["core.py", "tests/test_core.py"],
  dependency_target: "core.py",
  dependency_imports: [DECLARATION],
  imported_names: ["calculate"],
  symbol_match: true,
  symbol_match_ambiguous: false,
  symbol_match_reason: "Import declaration name matches the selected symbol",
  relationship: "direct_symbol_name_import",
  test_reasons: [
    "Path or filename matches a test discovery heuristic",
    "Directly imports the analyzed file",
  ],
  in_cycle: false,
};

const INDIRECT = {
  ...node({
    id: 3,
    name: "b.py",
    path: "b.py",
    symbol_count: 1,
    in_degree: 0,
    out_degree: 1,
  }),
  depth: 2,
  direct: false,
  is_test: false,
  score: 57,
  score_factors: ["Indirect dependency at depth 2 (+50)", "1 named import (+4)"],
  dependency_chain: ["core.py", "a.py", "b.py"],
  dependency_target: "a.py",
  dependency_imports: [
    { ...DECLARATION, module: "a", imported_name: "use", reason: "Resolved to a.py." },
  ],
  imported_names: ["use"],
  symbol_match: false,
  symbol_match_ambiguous: false,
  symbol_match_reason: null,
  relationship: "indirect_file_import",
  test_reasons: [],
  in_cycle: false,
};

const EDGE_A = {
  id: "e:2:1",
  source: 2,
  target: 1,
  source_path: "a.py",
  target_path: "core.py",
  import_count: 1,
  verified_count: 1,
  confidence: "verified",
  status: "resolved",
  imports: [DECLARATION],
  impact_role: "propagation",
};

const EDGE_B = {
  ...EDGE_A,
  id: "e:3:2",
  source: 3,
  target: 2,
  source_path: "b.py",
  target_path: "a.py",
  imports: [{ ...DECLARATION, module: "a", imported_name: "use" }],
  impact_role: "context",
};

const SYMBOL = {
  id: 10,
  repo_id: 1,
  file_id: 1,
  file_path: "core.py",
  parent_id: null,
  name: "calculate",
  qualname: "calculate",
  kind: "function",
  start_line: 1,
  start_col: 0,
  end_line: 2,
  end_col: 10,
  signature: "(value)",
  is_exported: true,
  visibility: "public",
  parameters: ["value"],
  language: "python",
  doc: null,
};

const REPORT = {
  repo_id: 1,
  generation: 1,
  path: "core.py",
  seed: SEED,
  symbols: [
    {
      id: 10,
      repo_id: 1,
      file_id: 1,
      name: "calculate",
      qualname: "calculate",
      kind: "function",
      start_line: 1,
      end_line: 2,
      signature: "(value)",
      is_exported: true,
      visibility: "public",
    },
  ],
  symbols_total: 1,
  selected_symbol: null,
  selected_symbol_ambiguous: false,
  selected_symbol_duplicate_count: 0,
  summary: {
    direct_count: 2,
    indirect_count: 1,
    affected_count: 3,
    affected_total: 3,
    direct_available: 2,
    test_count: 1,
    symbol_related_count: 0,
    ambiguous_symbol_match_count: 0,
    max_depth_reached: 2,
    cycle_detected: false,
    truncated: false,
    partial: false,
    ranking_note: "Scores order affected files by explainable dependency signals; they are not probabilities.",
  },
  direct_dependents: [DIRECT_TEST, DIRECT],
  indirect_dependents: [INDIRECT],
  test_candidates: [DIRECT_TEST],
  nodes: [SEED, DIRECT_TEST, DIRECT, INDIRECT],
  edges: [EDGE_A, EDGE_B],
  cycle_groups: [],
  limitations: [
    "Impact uses resolved local import declarations only.",
    "Static imports are not runtime calls.",
    "Symbol-level matches are not a call graph.",
    "Test candidates are heuristics and not evidence that a test executes the changed code.",
  ],
  meta: {
    depth: 5,
    max_depth: 5,
    max_nodes: 200,
    max_edges: 600,
    returned_nodes: 4,
    discovered_nodes: 4,
    returned_edges: 2,
    direct_available: 2,
    limited: false,
    truncated_nodes: false,
    truncated_edges: false,
    discovery_truncated: false,
    suggestion: null,
  },
};

function routes(impact: Record<string, unknown> = REPORT) {
  return [
    (url: string, init?: RequestInit) => {
      const parsed = new URL(url, "http://local");
      if (parsed.pathname === "/api/v1/repos" && !init?.method) {
        return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
      }
      if (parsed.pathname === "/api/v1/repos/1" && !init?.method) {
        return jsonResponse(repositoryFixture({ index_generation: 1 }));
      }
      if (parsed.pathname === "/api/v1/repos/1/symbols") {
        return jsonResponse({
          repo_id: 1,
          file: { path: "core.py", parse_status: "ok", parse_error: null, symbol_count: 1, import_count: 0 },
          total: 1,
          symbols: [SYMBOL],
        });
      }
      if (parsed.pathname === "/api/v1/repos/1/search") {
        return jsonResponse({
          results: [
            { name: "core.py", path: "core.py", size_bytes: 120, language: "python" },
          ],
        });
      }
      if (parsed.pathname === "/api/v1/repos/1/impact") {
        return jsonResponse(impact);
      }
      return undefined;
    },
  ];
}

async function ready() {
  render(<ImpactView />);
  return screen.findByText("Impact summary");
}

describe("ImpactView", () => {
  beforeEach(() => {
    nav.params = new URLSearchParams("repo=1&path=core.py");
    resetFlowControls();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders the impact report from a deep link", async () => {
    const fetchMock = installFetch(routes());
    await ready();

    expect(screen.getByRole("heading", { name: "Indirect dependents" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Potentially relevant tests" })).toBeInTheDocument();
    expect(screen.getAllByText("a.py").length).toBeGreaterThan(0);
    expect(screen.getAllByText("b.py").length).toBeGreaterThan(0);
    expect(screen.getByText(/impact 86/)).toBeInTheDocument();
    expect(screen.getByText(/not proof that a test/)).toBeInTheDocument();
    expect(screen.getByTestId("react-flow")).toBeInTheDocument();
    expect(screen.getByText("propagation edge")).toBeInTheDocument();
    expect(screen.getByText("contextual dependency")).toBeInTheDocument();
    expect(
      screen
        .getAllByRole("link", { name: /Open source/ })
        .some((link) => link.getAttribute("href") === "/explorer?repo=1&path=tests%2Ftest_core.py"),
    ).toBe(true);

    const impactCall = fetchMock.mock.calls.find(([url]) =>
      String(url).includes("/api/v1/repos/1/impact"),
    );
    expect(impactCall).toBeTruthy();
    expect(String(impactCall?.[0])).toContain("path=core.py");
    expect(String(impactCall?.[0])).toContain("depth=5");
  });

  it("selects a graph node and shows its dependency chain", async () => {
    installFetch(routes());
    await ready();

    await userEvent.click(screen.getByTestId("node-3"));

    expect((await screen.findAllByText(/core.py → a.py → b.py/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Why this score|Score factors/).length).toBeGreaterThan(0);
    expect(
      screen
        .getAllByRole("link", { name: /Open source/ })
        .some((link) => link.getAttribute("href") === "/explorer?repo=1&path=b.py"),
    ).toBe(true);
  });

  it("shows an empty state when no file is selected", async () => {
    nav.params = new URLSearchParams("repo=1");
    installFetch(routes());
    render(<ImpactView />);

    expect(await screen.findByText("Select a file to analyze")).toBeInTheDocument();
    expect(screen.queryByText("Direct dependents")).not.toBeInTheDocument();
  });

  it("searches for a file and analyzes it", async () => {
    nav.params = new URLSearchParams("repo=1");
    const fetchMock = installFetch(routes());
    render(<ImpactView />);

    const input = await screen.findByLabelText("Search impact file");
    await userEvent.type(input, "core");
    await userEvent.click(await screen.findByRole("button", { name: /core\.py/ }));
    await userEvent.click(screen.getByRole("button", { name: "Analyze file impact" }));

    expect(await screen.findByText("Impact summary")).toBeInTheDocument();
    const impactCall = fetchMock.mock.calls.find(([url]) =>
      String(url).includes("/api/v1/repos/1/impact"),
    );
    expect(String(impactCall?.[0])).toContain("path=core.py");
  });

  it("selects a symbol and includes it in the request", async () => {
    nav.params = new URLSearchParams("repo=1&path=core.py");
    const fetchMock = installFetch(routes());
    await ready();

    const select = screen.getByLabelText("Impact symbol");
    await waitFor(() => expect(select).not.toBeDisabled());
    await userEvent.selectOptions(select, "10");
    await userEvent.click(screen.getByRole("button", { name: "Analyze symbol impact" }));

    await waitFor(() => {
      const calls = fetchMock.mock.calls.filter(([url]) =>
        String(url).includes("/api/v1/repos/1/impact"),
      );
      expect(String(calls.at(-1)?.[0])).toContain("symbol_id=10");
    });
  });

  it("shows an error state when the impact request fails", async () => {
    installFetch([
      (url: string) => {
        if (String(url).includes("/api/v1/repos/1/impact")) {
          return jsonResponse({ error: { code: "impact_failed", message: "Impact failed safely." } }, 500);
        }
        return undefined;
      },
      ...routes(),
    ]);
    render(<ImpactView />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Impact failed safely.");
  });

  it("shows a loading state while the impact request is pending", async () => {
    installFetch([
      (url: string, init?: RequestInit) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos" && !init?.method) {
          return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        if (parsed.pathname === "/api/v1/repos/1/symbols") {
          return jsonResponse({
            repo_id: 1,
            file: { path: "core.py", parse_status: "ok", parse_error: null, symbol_count: 1, import_count: 0 },
            total: 1,
            symbols: [SYMBOL],
          });
        }
        if (parsed.pathname === "/api/v1/repos/1/impact") {
          return new Promise<Response>(() => {});
        }
        return undefined;
      },
    ]);
    render(<ImpactView />);

    expect(await screen.findByRole("button", { name: "Analyzing…" })).toBeInTheDocument();
  });

  it("keeps the report current when generations match", async () => {
    installFetch(routes());
    await ready();

    expect(screen.getByText(/Report matches the current repository generation/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(screen.queryByText(/repository was re-indexed/)).not.toBeInTheDocument();
  });

  it("warns on a generation change and refreshes the report", async () => {
    let repositoryGeneration = 1;
    let impactGeneration = 1;
    installFetch([
      (url: string, init?: RequestInit) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos/1" && !init?.method) {
          return jsonResponse(repositoryFixture({ index_generation: repositoryGeneration }));
        }
        if (parsed.pathname === "/api/v1/repos/1/impact") {
          return jsonResponse({ ...REPORT, generation: impactGeneration });
        }
        return undefined;
      },
      ...routes(),
    ]);
    await ready();

    repositoryGeneration = 2;
    await userEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(await screen.findByText(/repository was re-indexed/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh report" })).toBeInTheDocument();

    impactGeneration = 2;
    await userEvent.click(screen.getByRole("button", { name: "Refresh report" }));
    expect(await screen.findByText(/Report matches the current repository generation/)).toBeInTheDocument();
    expect(screen.queryByText(/repository was re-indexed/)).not.toBeInTheDocument();
  });

  it("shows an error when refreshing a stale report fails", async () => {
    let repositoryGeneration = 1;
    let impactCalls = 0;
    installFetch([
      (url: string, init?: RequestInit) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos/1" && !init?.method) {
          return jsonResponse(repositoryFixture({ index_generation: repositoryGeneration }));
        }
        if (parsed.pathname === "/api/v1/repos/1/impact") {
          impactCalls += 1;
          if (impactCalls > 1) {
            return jsonResponse(
              { error: { code: "impact_failed", message: "Refresh failed safely." } },
              500,
            );
          }
          return jsonResponse(REPORT);
        }
        return undefined;
      },
      ...routes(),
    ]);
    await ready();

    repositoryGeneration = 2;
    await userEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    await screen.findByText(/repository was re-indexed/);
    await userEvent.click(screen.getByRole("button", { name: "Refresh report" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Refresh failed safely.");
  });

  it("handles a failed generation check without marking the report stale", async () => {
    installFetch([
      (url: string, init?: RequestInit) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos/1" && !init?.method) {
          return jsonResponse(
            { error: { code: "repository_unavailable", message: "Generation check failed." } },
            500,
          );
        }
        return undefined;
      },
      ...routes(),
    ]);
    await ready();

    await userEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(await screen.findByText(/Could not verify the repository generation/)).toBeInTheDocument();
    expect(screen.queryByText(/repository was re-indexed/)).not.toBeInTheDocument();
  });

  it("does not retain an old report after switching repositories", async () => {
    installFetch([
      (url: string, init?: RequestInit) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos" && !init?.method) {
          return jsonResponse({
            repositories: [
              repositoryFixture(),
              repositoryFixture({ id: 2, name: "other-repo" }),
            ],
            total: 2,
          });
        }
        return undefined;
      },
      ...routes(),
    ]);
    await ready();

    await userEvent.selectOptions(screen.getByLabelText("Impact repository"), "2");
    expect(screen.getByText("Select a file to analyze")).toBeInTheDocument();
    expect(screen.queryByText("Impact summary")).not.toBeInTheDocument();
  });

  it("labels bounded results as partial", async () => {
    installFetch(
      routes({
        ...REPORT,
        summary: {
          ...REPORT.summary,
          affected_count: 2,
          affected_total: 10,
          direct_available: 5,
          partial: true,
          truncated: true,
        },
        meta: {
          ...REPORT.meta,
          limited: true,
          truncated_nodes: true,
        },
      }),
    );
    await ready();

    expect(screen.getByText(/Results are partial/)).toBeInTheDocument();
    expect(screen.getByText(/10 discovered in closure/)).toBeInTheDocument();
    expect(screen.getByText(/5 direct available/)).toBeInTheDocument();
    expect(screen.getByText("2 returned / 5 known")).toBeInTheDocument();
  });

  it("labels ambiguous symbol-name matches", async () => {
    const ambiguousDirect = {
      ...DIRECT,
      symbol_match: false,
      symbol_match_ambiguous: true,
      symbol_match_reason:
        "Import name matches 2 symbols with this name in the selected file; binding is ambiguous",
      relationship: "direct_symbol_name_ambiguous",
    };
    installFetch(
      routes({
        ...REPORT,
        selected_symbol: SYMBOL,
        selected_symbol_ambiguous: true,
        selected_symbol_duplicate_count: 2,
        direct_dependents: [ambiguousDirect],
        nodes: [SEED, ambiguousDirect],
      }),
    );
    await ready();

    expect(screen.getAllByText("ambiguous symbol name").length).toBeGreaterThan(0);
    expect(screen.getByText(/Import name matches 2 symbols/)).toBeInTheDocument();
    expect(screen.getByText(/receive no unique-match score bonus/)).toBeInTheDocument();
  });

  it("sends the symbol generation and rejects a stale symbol without retrying", async () => {
    nav.params = new URLSearchParams("repo=1&path=core.py");
    let symbolCalls = 0;
    let listCalls = 0;
    const fetchMock = installFetch([
      (url: string, init?: RequestInit) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos" && !init?.method) {
          listCalls += 1;
          return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        if (
          parsed.pathname === "/api/v1/repos/1/impact" &&
          parsed.searchParams.has("symbol_id")
        ) {
          symbolCalls += 1;
          return jsonResponse(
            {
              error: {
                code: "stale_generation",
                message: "The repository index changed. Refresh the data and try again.",
              },
            },
            409,
          );
        }
        return undefined;
      },
      ...routes(),
    ]);
    await ready();

    const select = screen.getByLabelText("Impact symbol");
    await waitFor(() => expect(select).not.toBeDisabled());
    await userEvent.selectOptions(select, "10");
    await userEvent.click(screen.getByRole("button", { name: "Analyze symbol impact" }));

    expect(await screen.findByText(/Choose the symbol again/)).toBeInTheDocument();
    expect(symbolCalls).toBe(1);
    const symbolUrl = fetchMock.mock.calls
      .map(([url]) => String(url))
      .find((url) => url.includes("symbol_id=10"));
    expect(new URL(symbolUrl ?? "", "http://local").searchParams.get("generation")).toBe("1");
    await waitFor(() => expect(listCalls).toBeGreaterThanOrEqual(2));
    expect((screen.getByLabelText("Impact symbol") as HTMLSelectElement).value).toBe("");
  });

  it("reports a stale symbol when the refresh also fails", async () => {
    nav.params = new URLSearchParams("repo=1&path=core.py");
    let failRefresh = false;
    installFetch([
      (url: string, init?: RequestInit) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos" && !init?.method) {
          if (failRefresh) {
            return jsonResponse(
              { error: { code: "refresh_failed", message: "Refresh failed safely." } },
              500,
            );
          }
          return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        if (
          parsed.pathname === "/api/v1/repos/1/impact" &&
          parsed.searchParams.has("symbol_id")
        ) {
          return jsonResponse(
            { error: { code: "stale_generation", message: "Stale." } },
            409,
          );
        }
        return undefined;
      },
      ...routes(),
    ]);
    await ready();
    failRefresh = true;

    const select = screen.getByLabelText("Impact symbol");
    await waitFor(() => expect(select).not.toBeDisabled());
    await userEvent.selectOptions(select, "10");
    await userEvent.click(screen.getByRole("button", { name: "Analyze symbol impact" }));

    expect(await screen.findByText(/Choose the symbol again/)).toBeInTheDocument();
    expect(await screen.findByText("Refresh failed safely.")).toBeInTheDocument();
  });
});
