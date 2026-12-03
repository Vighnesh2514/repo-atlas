import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { FunctionsView } from "@/components/functions/functions-view";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

const push = vi.fn();
const replace = vi.fn();
let search = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace }),
  useSearchParams: () => search,
}));

function fn(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    repo_id: 1,
    file_id: 1,
    file_path: "lib/calc.py",
    name: "apply_discount",
    qualname: "apply_discount",
    kind: "function",
    start_line: 1,
    end_line: 2,
    signature: "def apply_discount(value):",
    is_exported: false,
    visibility: "public",
    language: "python",
    outgoing_calls: 0,
    incoming_calls: 1,
    unresolved_calls: 0,
    ...overrides,
  };
}

function graph(overrides: Record<string, unknown> = {}) {
  return {
    repo_id: 1,
    generation: 1,
    seed_symbol_id: 1,
    depth: 1,
    direction: "both",
    nodes: [
      { ...fn(), depth: 0 },
      {
        ...fn({
          id: 2,
          file_path: "main.py",
          name: "calculate_total",
          qualname: "calculate_total",
          start_line: 4,
          end_line: 5,
          outgoing_calls: 1,
          incoming_calls: 1,
        }),
        depth: 1,
      },
    ],
    edges: [
      {
        id: 10,
        source_symbol_id: 2,
        target_symbol_id: 1,
        source_qualname: "calculate_total",
        target_qualname: "apply_discount",
        source_name: "calculate_total",
        target_name: "apply_discount",
        source_path: "main.py",
        target_path: "lib/calc.py",
        line: 5,
        col: 12,
        callee: "apply_discount",
        status: "resolved",
        confidence: "verified",
        resolution: "python_module",
        reason: "import_binding",
      },
    ],
    unresolved_calls: [],
    meta: {
      returned_nodes: 2,
      returned_edges: 1,
      omitted_nodes: 0,
      omitted_edges: 0,
      node_limit: 100,
      edge_limit: 300,
      depth: 1,
      direction: "both",
      limited: false,
      suggestion: null,
    },
    ...overrides,
  };
}

function routes(options: {
  functions?: unknown[];
  graph?: Record<string, unknown>;
  impact?: Record<string, unknown>;
  onGraph?: (url: URL) => void;
}) {
  return [
    (url: string, init?: RequestInit) => {
      if (url.endsWith("/api/v1/repos") && !init?.method) {
        return jsonResponse({
          repositories: [repositoryFixture({ status: "ready" })],
          total: 1,
        });
      }
      if (url.includes("/functions/1/graph")) {
        options.onGraph?.(new URL(url, "http://local"));
        return jsonResponse(options.graph ?? graph());
      }
      if (url.includes("/functions/1/impact")) {
        return jsonResponse(
          options.impact ?? {
            repo_id: 1,
            generation: 1,
            seed: fn(),
            depth: 5,
            summary: {
              direct_count: 1,
              transitive_count: 0,
              affected_count: 1,
              affected_total: 1,
              affected_files: 1,
              max_depth_reached: 1,
              truncated: false,
            },
            affected_functions: [
              {
                ...fn({
                  id: 2,
                  file_path: "main.py",
                  name: "calculate_total",
                  qualname: "calculate_total",
                }),
                depth: 1,
                direct: true,
                dependency_chain: ["lib/calc.py:apply_discount", "main.py:calculate_total"],
                call_site: {
                  line: 5,
                  col: 12,
                  callee: "apply_discount",
                  confidence: "verified",
                  resolution: "python_module",
                },
                explanation: "Directly calls apply_discount at main.py:5.",
                relationship: "direct_caller",
              },
            ],
            affected_files: ["main.py"],
            limitations: ["Static calls only."],
          },
        );
      }
      if (url.includes("/functions")) {
        return jsonResponse({
          repo_id: 1,
          generation: 1,
          total: 1,
          limit: 60,
          offset: 0,
          functions: options.functions ?? [fn()],
        });
      }
      return undefined;
    },
  ];
}

describe("FunctionsView", () => {
  afterEach(() => {
    search = new URLSearchParams();
    push.mockReset();
    replace.mockReset();
    vi.unstubAllGlobals();
  });

  it("lists functions and shows callers, callees and cross-file call sites", async () => {
    installFetch(routes({}));
    render(<FunctionsView />);

    expect(await screen.findByRole("button", { name: /apply_discount/i })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Callers" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Callees" })).toBeInTheDocument();
    expect(await screen.findByText(/cross-file/i)).toBeInTheDocument();
    expect(screen.getAllByText(/call at line 5/i).length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: /open source/i })).toHaveAttribute(
      "href",
      "/explorer?repo=1&path=lib%2Fcalc.py&line=1",
    );
  });

  it("shows unresolved calls separately and never as a resolved caller", async () => {
    installFetch(
      routes({
        graph: graph({
          edges: [],
          unresolved_calls: [
            {
              id: 20,
              source_symbol_id: 1,
              source_qualname: "apply_discount",
              source_path: "lib/calc.py",
              callee: "dynamic_target",
              callee_name: "dynamic_target",
              line: 8,
              col: 5,
              status: "unresolved",
              confidence: "estimated",
              resolution: "dynamic",
              reason: "Dynamic call target cannot be resolved statically.",
            },
          ],
        }),
      }),
    );
    render(<FunctionsView />);

    expect(await screen.findByRole("heading", { name: /unresolved calls/i })).toBeInTheDocument();
    expect(screen.getByText("dynamic_target")).toBeInTheDocument();
    expect(screen.getByText(/cannot be resolved statically/i)).toBeInTheDocument();
    expect(screen.queryByText(/^call at line 8$/i)).not.toBeInTheDocument();
  });

  it("requests a deeper graph when the depth control changes", async () => {
    const depths: string[] = [];
    installFetch(routes({ onGraph: (url) => depths.push(url.searchParams.get("depth") ?? "") }));
    render(<FunctionsView />);

    await screen.findByRole("button", { name: /apply_discount/i });
    await userEvent.selectOptions(screen.getByLabelText(/call graph depth/i), "3");

    await waitFor(() => expect(depths).toContain("3"));
  });

  it("loads call impact on demand and distinguishes direct callers", async () => {
    installFetch(routes({}));
    render(<FunctionsView />);

    await userEvent.click(await screen.findByRole("button", { name: /analyze call impact/i }));

    expect(await screen.findByRole("heading", { name: "Call impact" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /direct callers/i })).toBeInTheDocument();
    expect(screen.getByText(/directly calls apply_discount at main.py:5/i)).toBeInTheDocument();
    expect(screen.getByText(/static potential impact/i)).toBeInTheDocument();
  });

  it("navigates to a related function and keeps the selection accessible", async () => {
    installFetch(routes({}));
    render(<FunctionsView />);

    const related = await screen.findByRole("button", { name: /open calculate_total/i });
    await userEvent.click(related);

    expect(replace).toHaveBeenCalledWith(
      expect.stringContaining("symbol=2"),
      expect.anything(),
    );
  });

  it("renders an empty graph without inventing relationships", async () => {
    installFetch(
      routes({
        graph: graph({
          nodes: [{ ...fn(), depth: 0 }],
          edges: [],
          unresolved_calls: [],
        }),
      }),
    );
    render(<FunctionsView />);

    expect(await screen.findByText(/no resolved callers/i)).toBeInTheDocument();
    expect(screen.getByText(/no resolved outgoing calls/i)).toBeInTheDocument();
  });

  it("shows a retryable list error", async () => {
    installFetch([
      (url: string, init?: RequestInit) =>
        url.endsWith("/api/v1/repos") && !init?.method
          ? jsonResponse({
              repositories: [repositoryFixture({ status: "ready" })],
              total: 1,
            })
          : url.includes("/functions")
            ? Promise.resolve(
                jsonResponse(
                  { error: { code: "boom", message: "Functions failed." } },
                  500,
                ),
              )
            : undefined,
    ]);
    render(<FunctionsView />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/functions failed/i);
  });
});
