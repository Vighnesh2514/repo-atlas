import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ArchitectureView } from "@/components/architecture/architecture-view";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";
import { flowControls, resetFlowControls } from "./react-flow-mock";

vi.mock("@xyflow/react", () => import("./react-flow-mock"));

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

function node(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    name: "app.py",
    path: "app.py",
    dir_path: "",
    extension: ".py",
    language: "python",
    symbol_count: 3,
    import_count: 2,
    parse_status: "ok",
    size_bytes: 120,
    external_imports: 1,
    unresolved_imports: 0,
    ambiguous_imports: 0,
    in_degree: 0,
    out_degree: 1,
    is_isolated: false,
    ...overrides,
  };
}

const APP = node();
const UTIL = node({
  id: 2,
  name: "util.py",
  path: "lib/util.py",
  dir_path: "lib",
  symbol_count: 5,
  import_count: 0,
  external_imports: 0,
  in_degree: 1,
  out_degree: 0,
});
const ISOLATED = node({
  id: 3,
  name: "solo.py",
  path: "solo.py",
  symbol_count: 1,
  import_count: 0,
  external_imports: 0,
  in_degree: 0,
  out_degree: 0,
  is_isolated: true,
});

const DECLARATION = {
  module: "./lib/util",
  imported_name: "helper",
  alias: null,
  import_type: "named",
  kind: "imports",
  is_type_only: false,
  line: 1,
  status: "resolved",
  confidence: "verified",
  resolution: "relative",
  reason: "Resolved to lib/util.py.",
};

const EDGE = {
  id: "e:1:2",
  source: 1,
  target: 2,
  source_path: "app.py",
  target_path: "lib/util.py",
  import_count: 2,
  verified_count: 2,
  confidence: "verified",
  status: "resolved",
  imports: [
    DECLARATION,
    { ...DECLARATION, imported_name: "other", line: 2 },
  ],
};

const STATISTICS = {
  files: 3,
  resolved_pairs: 1,
  resolved_imports: 2,
  isolated_files: 1,
  weak_components: 2,
  largest_component: 2,
  external_imports: 1,
  unresolved_imports: 0,
  ambiguous_imports: 0,
  parse_error_files: 0,
  languages: { python: 3 },
  directories: { "": 2, lib: 1 },
  top_inbound: [{ id: 2, name: "util.py", path: "lib/util.py", count: 1 }],
  top_outbound: [{ id: 1, name: "app.py", path: "app.py", count: 1 }],
};

const META = {
  total_nodes: 3,
  total_edges: 1,
  returned_nodes: 3,
  returned_edges: 1,
  omitted_nodes: 0,
  omitted_edges: 0,
  limited: false,
  node_limit: 150,
  edge_limit: 300,
  filters: {
    directory: "",
    language: null,
    extension: null,
    query: null,
    include_isolated: true,
  },
  suggestion: null,
};

const GRAPH = {
  repo_id: 1,
  generation: 1,
  nodes: [APP, UTIL, ISOLATED],
  edges: [EDGE],
  statistics: STATISTICS,
  meta: META,
};

function details(overrides: Record<string, unknown> = {}) {
  return {
    ...APP,
    incoming: [],
    outgoing: [{ node: UTIL, import_count: 2, imports: [DECLARATION] }],
    incoming_files: [],
    outgoing_files: ["lib/util.py"],
    non_resolved: [
      {
        module: "requests",
        imported_name: null,
        alias: null,
        import_type: "module",
        kind: "imports",
        is_type_only: false,
        line: 3,
        status: "external",
        confidence: "verified",
        resolution: "package_entry",
        reason: "External package; not part of this repository.",
      },
    ],
    ...overrides,
  };
}

const NEIGHBORHOOD = {
  repo_id: 1,
  generation: 1,
  seed: APP,
  depth: 1,
  direction: "both",
  nodes: [APP, UTIL],
  edges: [EDGE],
  meta: {
    total_reachable: 1,
    returned_nodes: 2,
    returned_edges: 1,
    omitted_nodes: 0,
    omitted_edges: 0,
    limited: false,
    node_limit: 50,
    edge_limit: 100,
    depth: 1,
    direction: "both",
    suggestion: null,
  },
};

function baseRoutes(url: string, init?: RequestInit) {
  const parsed = new URL(url, "http://local");
  if (parsed.pathname === "/api/v1/repos" && !init?.method) {
    return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
  }
  if (parsed.pathname === "/api/v1/repos/1/graph/nodes/1") {
    return jsonResponse({ repo_id: 1, generation: 1, node: details() });
  }
  if (parsed.pathname === "/api/v1/repos/1/graph/nodes/2") {
    return jsonResponse({
      repo_id: 1,
      generation: 1,
      node: details({
        ...UTIL,
        incoming: [{ node: APP, import_count: 2, imports: [DECLARATION] }],
        outgoing: [],
        incoming_files: ["app.py"],
        outgoing_files: [],
        non_resolved: [],
      }),
    });
  }
  if (parsed.pathname === "/api/v1/repos/1/graph/search") {
    return jsonResponse({ repo_id: 1, query: "util", total: 1, nodes: [UTIL] });
  }
  if (parsed.pathname === "/api/v1/repos/1/graph/neighborhood") {
    return jsonResponse(NEIGHBORHOOD);
  }
  if (parsed.pathname === "/api/v1/repos/1/graph") {
    return jsonResponse(GRAPH);
  }
  return undefined;
}

function renderView() {
  return render(<ArchitectureView />);
}

async function waitForGraph() {
  return screen.findByTestId("react-flow");
}

describe("ArchitectureView", () => {
  beforeEach(() => {
    resetFlowControls();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders nodes, edges and graph statistics", async () => {
    installFetch([(url, init) => baseRoutes(url, init)]);
    renderView();

    expect(await screen.findByTestId("node-1")).toBeInTheDocument();
    expect(screen.getByTestId("node-2")).toBeInTheDocument();
    expect(screen.getByTestId("edge-e:1:2")).toBeInTheDocument();
    expect(screen.getByText("Graph statistics")).toBeInTheDocument();
    expect(screen.getByText("Most depended on")).toBeInTheDocument();
    expect(screen.getByText("3 nodes · 1 edges")).toBeInTheDocument();
  });

  it("shows node details and links to the code explorer", async () => {
    installFetch([(url, init) => baseRoutes(url, init)]);
    renderView();
    await waitForGraph();

    await userEvent.click(screen.getByTestId("node-1"));

    expect(await screen.findByRole("link", { name: /open in code explorer/i })).toHaveAttribute(
      "href",
      "/explorer?repo=1&path=app.py",
    );
    expect(screen.getByRole("link", { name: /analyze impact/i })).toHaveAttribute(
      "href",
      "/impact?repo=1&path=app.py",
    );
    expect(screen.getByText("No resolved incoming imports.")).toBeInTheDocument();
    expect(screen.getByText("Non-drawn imports: 1")).toBeInTheDocument();
  });

  it("shows import declarations when an edge is selected", async () => {
    installFetch([(url, init) => baseRoutes(url, init)]);
    renderView();
    await waitForGraph();

    await userEvent.click(screen.getByTestId("edge-e:1:2"));

    expect(await screen.findByText("Relationship")).toBeInTheDocument();
    expect(screen.getAllByText("./lib/util").length).toBeGreaterThan(0);
    expect(screen.getByText("2 import declarations")).toBeInTheDocument();
    expect(screen.getByText(/not a verified function call/i)).toBeInTheDocument();
  });

  it("searches for a node and opens its details", async () => {
    installFetch([(url, init) => baseRoutes(url, init)]);
    renderView();
    await waitForGraph();

    await userEvent.type(screen.getByLabelText(/search graph nodes/i), "util");
    const results = await screen.findByTestId("graph-search-results");
    const resultButton = await within(results).findByRole("button", {
      name: /lib\/util\.py/,
    });

    await userEvent.click(resultButton);

    await waitFor(() =>
      expect(screen.getByText("No resolved outgoing imports.")).toBeInTheDocument(),
    );
    expect(screen.getAllByText("app.py").length).toBeGreaterThan(0);
  });

  it("sends the language filter to the API", async () => {
    const fetchMock = installFetch([(url, init) => baseRoutes(url, init)]);
    renderView();
    await waitForGraph();

    await userEvent.selectOptions(screen.getByLabelText("Language filter"), "python");

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes("language=python")),
      ).toBe(true),
    );
  });

  it("wires zoom and fit controls", async () => {
    installFetch([(url, init) => baseRoutes(url, init)]);
    renderView();
    await waitForGraph();

    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    await userEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    await userEvent.click(screen.getByRole("button", { name: "Fit view" }));
    await userEvent.click(screen.getByRole("button", { name: "Reset view" }));

    expect(flowControls.zoomIn).toHaveBeenCalledTimes(1);
    expect(flowControls.zoomOut).toHaveBeenCalledTimes(1);
    expect(flowControls.setViewport).toHaveBeenCalled();
  });

  it("expands a selected node neighborhood", async () => {
    installFetch([(url, init) => baseRoutes(url, init)]);
    renderView();
    await waitForGraph();

    await userEvent.click(screen.getByTestId("node-1"));
    await screen.findByRole("link", { name: /open in code explorer/i });

    await userEvent.click(screen.getByRole("button", { name: /expand neighborhood/i }));

    await waitFor(() => expect(screen.getByText(/back to overview/i)).toBeInTheDocument());
    expect(screen.getByText("2 nodes · 1 edges")).toBeInTheDocument();
  });

  it("renders the loading state", async () => {
    installFetch([
      (url, init) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos" && !init?.method) {
          return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        if (parsed.pathname === "/api/v1/repos/1/graph") {
          return new Promise<Response>(() => {});
        }
        return undefined;
      },
    ]);
    renderView();

    expect(await screen.findByText("Loading graph")).toBeInTheDocument();
  });

  it("renders a retryable error state", async () => {
    let attempts = 0;
    installFetch([
      (url, init) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos" && !init?.method) {
          return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        if (parsed.pathname === "/api/v1/repos/1/graph") {
          attempts += 1;
          return attempts === 1
            ? jsonResponse({ error: { code: "boom", message: "Graph failed." } }, 500)
            : jsonResponse(GRAPH);
        }
        if (parsed.pathname === "/api/v1/repos/1/graph/nodes/1") {
          return jsonResponse({ repo_id: 1, generation: 1, node: details() });
        }
        return undefined;
      },
    ]);
    renderView();

    expect(await screen.findByText("Graph failed.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /try again/i }));
    expect(await screen.findByTestId("node-1")).toBeInTheDocument();
  });

  it("renders the empty graph state", async () => {
    installFetch([
      (url, init) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos" && !init?.method) {
          return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        if (parsed.pathname === "/api/v1/repos/1/graph") {
          return jsonResponse({ ...GRAPH, nodes: [], edges: [], meta: { ...META, total_nodes: 0, total_edges: 0, returned_nodes: 0, returned_edges: 0 } });
        }
        return undefined;
      },
    ]);
    renderView();

    expect(await screen.findByText("No files in this view")).toBeInTheDocument();
  });

  it("surfaces limit metadata", async () => {
    installFetch([
      (url, init) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos" && !init?.method) {
          return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
        }
        if (parsed.pathname === "/api/v1/repos/1/graph") {
          return jsonResponse({
            ...GRAPH,
            meta: {
              ...META,
              limited: true,
              omitted_nodes: 12,
              omitted_edges: 20,
              suggestion: "Narrow by folder.",
            },
          });
        }
        return undefined;
      },
    ]);
    renderView();

    expect(await screen.findByText(/graph limited/i)).toBeInTheDocument();
    expect(screen.getByText(/narrow by folder/i)).toBeInTheDocument();
  });

  it("refreshes the graph when a node id belongs to a stale generation", async () => {
    let overviewCalls = 0;
    let nodeCalls = 0;
    const fetchMock = installFetch([
      (url: string, init?: RequestInit) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos/1/graph") {
          overviewCalls += 1;
        }
        if (parsed.pathname === "/api/v1/repos/1/graph/nodes/1") {
          nodeCalls += 1;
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
        return baseRoutes(url, init);
      },
    ]);
    renderView();
    await waitForGraph();
    const before = overviewCalls;

    await userEvent.click(screen.getByTestId("node-1"));

    expect(await screen.findByText(/repository index changed/i)).toBeInTheDocument();
    await waitFor(() => expect(overviewCalls).toBeGreaterThan(before));
    expect(nodeCalls).toBe(1);
    const nodeUrl = fetchMock.mock.calls
      .map(([url]) => String(url))
      .find((url) => url.includes("/graph/nodes/1"));
    expect(new URL(nodeUrl ?? "", "http://local").searchParams.get("generation")).toBe("1");
  });
});
