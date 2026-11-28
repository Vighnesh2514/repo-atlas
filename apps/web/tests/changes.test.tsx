import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChangesView } from "@/components/changes/changes-view";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

const nav = vi.hoisted(() => ({
  params: new URLSearchParams("repo=1&path=app.py"),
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

const STATUS = {
  repo_id: 1,
  available: true,
  is_git: true,
  root_mode: "exact",
  error_code: null,
  error_message: null,
  branch: "main",
  head: "285d06fcf4d018d06126736ae9ca442263be388c",
  head_short: "285d06f",
  detached: false,
  empty_repo: false,
  dirty: true,
  staged_count: 1,
  unstaged_count: 1,
  untracked_count: 1,
  conflicted_count: 0,
  limitations: [],
  git: {
    branch: "main",
    head: "285d06fcf4d018d06126736ae9ca442263be388c",
    head_short: "285d06f",
    detached: false,
    empty_repo: false,
  },
};

const APP_CHANGE = {
  path: "app.py",
  old_path: null,
  change_type: "modified",
  staged_status: "M",
  unstaged_status: "M",
  staged: true,
  unstaged: true,
  untracked: false,
  binary: false,
  additions: 2,
  deletions: 1,
  index_state: "indexed",
  index_generation: 1,
  warnings: [],
};

const OLD_CHANGE = {
  ...APP_CHANGE,
  path: "src/new name.py",
  old_path: "src/old name.py",
  change_type: "renamed",
  staged: true,
  unstaged: false,
};

const UNTRACKED_CHANGE = {
  ...APP_CHANGE,
  path: "notes.txt",
  change_type: "untracked",
  staged: false,
  unstaged: false,
  untracked: true,
  additions: 1,
  deletions: 0,
  index_state: "unindexed",
  index_generation: null,
};

const BINARY_CHANGE = {
  ...APP_CHANGE,
  path: "image.bin",
  change_type: "modified",
  binary: true,
  additions: null,
  deletions: null,
};

const CHANGES = [APP_CHANGE, OLD_CHANGE, UNTRACKED_CHANGE, BINARY_CHANGE];

const APP_DIFF = {
  path: "app.py",
  old_path: null,
  change_type: "modified",
  scope: "working",
  old_mode: "100644",
  new_mode: "100644",
  binary: false,
  truncated: false,
  additions: 1,
  deletions: 1,
  hunks: [
    {
      old_start: 1,
      old_lines: 2,
      new_start: 1,
      new_lines: 2,
      lines: [
        { kind: "context", old_line: 1, new_line: 1, content: "def greet(name):" },
        { kind: "removed", old_line: 2, new_line: null, content: "    return 'hello'" },
        { kind: "added", old_line: null, new_line: 2, content: "    return 'bonjour'" },
      ],
    },
  ],
  warnings: [],
};

const UNTRACKED_DIFF = {
  ...APP_DIFF,
  path: "notes.txt",
  change_type: "untracked",
  scope: "untracked",
  additions: 1,
  deletions: 0,
  hunks: [
    {
      old_start: 0,
      old_lines: 0,
      new_start: 1,
      new_lines: 1,
      lines: [{ kind: "added", old_line: null, new_line: 1, content: "draft" }],
    },
  ],
};

const BINARY_DIFF = {
  ...APP_DIFF,
  path: "image.bin",
  binary: true,
  hunks: [],
  additions: 0,
  deletions: 0,
  warnings: ["Binary file content is not rendered as text."],
};

const RENAMED_DIFF = {
  ...APP_DIFF,
  path: "src/new name.py",
  old_path: "src/old name.py",
  change_type: "renamed",
  truncated: true,
};

const COMMITS = {
  repo_id: 1,
  commits: [
    {
      hash: "285d06fcf4d018d06126736ae9ca442263be388c",
      short_hash: "285d06f",
      author: "RepoAtlas Tests",
      committed_at: "2026-11-27T10:00:00+00:00",
      subject: "add git intelligence",
      parents: [],
      changed_files: ["app.py", "notes.txt"],
      file_count: 2,
      files_truncated: false,
      warnings: [],
    },
  ],
  returned: 1,
  limit: 15,
  has_more: false,
  empty_repo: false,
  warnings: [],
};

const IMPACT_NODE = {
  id: 2,
  name: "a.py",
  path: "a.py",
  dir_path: "",
  extension: ".py",
  language: "python",
  symbol_count: 1,
  import_count: 1,
  parse_status: "ok",
  size_bytes: 60,
  external_imports: 0,
  unresolved_imports: 0,
  ambiguous_imports: 0,
  in_degree: 0,
  out_degree: 1,
  is_isolated: false,
  depth: 1,
  direct: true,
  is_test: false,
  score: 89,
  score_factors: ["Direct dependent (+70)"],
  dependency_chain: ["core.py", "a.py"],
  dependency_target: "core.py",
  dependency_imports: [
    {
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
    },
  ],
  imported_names: ["calculate"],
  symbol_match: true,
  symbol_match_ambiguous: false,
  symbol_match_reason: "Import declaration matches a changed symbol name.",
  relationship: "direct_symbol_name_import",
  test_reasons: [],
  in_cycle: false,
  impacted_by: ["core.py"],
  confidence: "verified",
  changed_file: false,
  evidence: "static_import",
};

const IMPACT_TEST_NODE = {
  ...IMPACT_NODE,
  id: 3,
  name: "test_core.py",
  path: "tests/test_core.py",
  is_test: true,
  score: 99,
  dependency_chain: ["core.py", "tests/test_core.py"],
  test_reasons: ["Path or filename matches a test discovery heuristic"],
};

const CHANGE_IMPACT = {
  repo_id: 1,  generation: 1,
  git: {
    branch: "main",
    head: STATUS.head,
    head_short: "285d06f",
    detached: false,
    empty_repo: false,
    base_revision: "HEAD",
  },
  freshness: {
    state: "partially_current",
    checked_files: 4,
    total_indexed_files: 4,
    stale_count: 1,
    stale_files: [
      {
        path: "core.py",
        reason: "The file content differs from the last successful index.",
        components: ["ast", "symbols"],
      },
    ],
    truncated: false,
    scan_in_progress: false,
    reindex_recommended: true,
    generation: 1,
    last_indexed_at: "2026-11-27T10:00:00.000Z",
    content_verified: false,
    verified_files: 2,
    hash_checked_files: 2,
    hash_budget_bytes: 16777216,
    message: "1 indexed file(s) differ from the working tree.",
  },
  changed_files: [
    {
      path: "core.py",
      old_path: null,
      change_type: "modified",
      staged: false,
      unstaged: true,
      untracked: false,
      binary: false,
      additions: 3,
      deletions: 2,
      index_state: "indexed",
      indexed: true,
      warnings: [],
      symbol_analysis: {
        status: "complete",
        reason: null,
        base_available: true,
        current_available: true,
        language: "python",
        added: [],
        modified: [
          {
            name: "calculate",
            qualname: "calculate",
            kind: "function",
            start_line: 1,
            end_line: 2,
            signature: "def calculate(value):",
            is_exported: false,
            change: "modified",
            ambiguous: false,
            old_name: null,
            old_qualname: null,
            old_start_line: 1,
            old_end_line: 2,
            old_signature: "def calculate(value):",
          },
        ],
        deleted: [],
        renamed: [],
        counts: { added: 0, modified: 1, deleted: 0, renamed: 0, total: 1 },
        truncated: false,
      },
    },
  ],
  direct_dependents: [IMPACT_NODE, IMPACT_TEST_NODE],
  indirect_dependents: [],
  dependency_chains: [
    {
      seed_path: "core.py",
      dependent_path: "a.py",
      chain: ["core.py", "a.py"],
      depth: 1,
      confidence: "verified",
      relationship: "direct_symbol_name_import",
    },
  ],
  suggested_tests: [
    {
      path: "tests/test_core.py",
      evidence: "discovered",
      reasons: ["Path or filename matches a test discovery heuristic"],
      confidence: "verified",
      direct: true,
      depth: 1,
      dependency_chain: ["core.py", "tests/test_core.py"],
      impacted_by: ["core.py"],
    },
  ],
  cycle_groups: [],
  summary: {
    changed_file_count: 1,
    changed_symbol_count: 1,
    added_symbol_count: 0,
    modified_symbol_count: 1,
    deleted_symbol_count: 0,
    renamed_symbol_count: 0,
    direct_count: 2,
    indirect_count: 0,
    affected_count: 2,
    test_count: 1,
    discovered_test_count: 1,
    heuristic_test_count: 0,
    max_depth_reached: 1,
    cycle_detected: false,
    partial: true,
    truncated: false,
    impact_verified: false,
    freshness_state: "partially_current",
    ranking_note: "Structural signals only.",
  },
  limitations: [
    "A static import is not a runtime call.",
    "No test was executed and no result is claimed.",
  ],
  meta: {
    max_changed_files: 200,
    returned_changed_files: 1,
    max_symbols_per_file: 100,
    returned_symbols: 1,
    max_depth: 5,
    max_nodes: 300,
    max_edges: 800,
    returned_nodes: 2,
    max_chains: 100,
    returned_chains: 1,
    max_tests: 100,
    returned_tests: 1,
    changed_truncated: false,
    symbols_truncated: false,
    seeds_truncated: false,
    impact_truncated: false,
    tests_truncated: false,
    truncated: false,
    warnings: [],
    suggestion: null,
  },
};

const REVIEW_STATUS = {
  repo_id: 1,
  ai: {
    enabled: false,
    configured: false,
    provider: "none",
    model: null,
    local: false,
    config_error: "provider_not_configured",
    limits: {
      context_tokens: 6000,
      output_tokens: 800,
      timeout_seconds: 30,
      max_retries: 1,
      temperature: 0.1,
    },
  },
  consent: {
    required: false,
    consented: false,
    current: false,
    consented_at: null,
    config_fingerprint: "sha256:" + "0".repeat(64),
  },
  review: {
    can_review: false,
    blocking_reasons: ["ai_disabled"],
    scopes: ["working", "staged", "unstaged"],
    categories: ["correctness"],
    severities: ["critical", "high", "medium", "low", "info"],
    statuses: ["confirmed", "potential", "recommendation"],
    confidences: ["high", "medium", "low"],
    limits: {
      max_changed_files: 20,
      max_evidence: 20,
      max_findings: 20,
      max_direct_dependents: 5,
      max_tests: 5,
      max_depth: 3,
    },
  },
  index: {
    generation: 1,
    last_indexed_at: "2026-11-27T10:00:00.000Z",
    status: "ready",
  },
};

function routes(options: {
  status?: Record<string, unknown>;
  changes?: Record<string, unknown>[];
  diff?: Record<string, unknown>;
  diffError?: boolean;
  statusPending?: boolean;
  changeImpact?: Record<string, unknown>;
} = {}) {
  const status = options.status ?? STATUS;
  const changes = options.changes ?? CHANGES;
  return [
    (url: string, init?: RequestInit) => {
      const parsed = new URL(url, "http://local");
      if (parsed.pathname === "/api/v1/repos" && !init?.method) {
        return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
      }
      if (parsed.pathname === "/api/v1/repos/1/git/status") {
        return options.statusPending
          ? new Promise<Response>(() => {})
          : jsonResponse(status);
      }
      if (parsed.pathname === "/api/v1/repos/1/change-impact") {
        return jsonResponse(options.changeImpact ?? CHANGE_IMPACT);
      }
      if (parsed.pathname === "/api/v1/repos/1/review/status") {
        return jsonResponse(REVIEW_STATUS);
      }
      if (parsed.pathname === "/api/v1/repos/1/git/changes") {
        const scope = parsed.searchParams.get("scope");
        const filtered =
          scope === "staged"
            ? changes.filter((item) => item.staged)
            : scope === "unstaged"
              ? changes.filter((item) => item.unstaged)
              : scope === "untracked"
                ? changes.filter((item) => item.untracked)
                : changes;
        return jsonResponse({
          repo_id: 1,
          scope,
          page: 1,
          page_size: 200,
          total: filtered.length,
          has_more: false,
          changes: filtered,
          git: STATUS.git,
          limitations: [],
        });
      }
      if (parsed.pathname === "/api/v1/repos/1/git/diff") {
        if (options.diffError) {
          return jsonResponse(
            { error: { code: "git_timeout", message: "Git diff timed out." } },
            504,
          );
        }
        const path = parsed.searchParams.get("path");
        if (options.diff) {
          return jsonResponse(options.diff);
        }
        if (path === "notes.txt") {
          return jsonResponse(UNTRACKED_DIFF);
        }
        if (path === "image.bin") {
          return jsonResponse(BINARY_DIFF);
        }
        if (path === "src/new name.py") {
          return jsonResponse(RENAMED_DIFF);
        }
        return jsonResponse(APP_DIFF);
      }
      if (parsed.pathname === "/api/v1/repos/1/git/commits") {
        return jsonResponse(COMMITS);
      }
      return undefined;
    },
  ];
}

async function ready() {
  render(<ChangesView />);
  await screen.findAllByText("app.py");
}

describe("ChangesView", () => {
  beforeEach(() => {
    nav.params = new URLSearchParams("repo=1&path=app.py");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders Git status, changed files and a unified diff", async () => {
    const fetchMock = installFetch(routes());
    render(<ChangesView />);

    expect(await screen.findByText("main")).toBeInTheDocument();
    expect(screen.getByText("285d06f")).toBeInTheDocument();
    expect(screen.getByText("working tree changed")).toBeInTheDocument();
    expect((await screen.findAllByText("app.py")).length).toBeGreaterThan(0);
    expect(await screen.findByText("def greet(name):")).toBeInTheDocument();
    expect(screen.getByText(/return 'hello'/)).toBeInTheDocument();
    expect(screen.getByText(/return 'bonjour'/)).toBeInTheDocument();
    expect(screen.getAllByText("+1").length).toBeGreaterThan(0);
    expect(screen.getAllByText("−1").length).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { name: "Recent commits" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "AI code review" })).toBeInTheDocument();
    expect(screen.getByText("add git intelligence")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open in Code Explorer/ })).toHaveAttribute(
      "href",
      "/explorer?repo=1&path=app.py",
    );

    const diffCall = fetchMock.mock.calls.find(([url]) =>
      String(url).includes("/git/diff"),
    );
    expect(String(diffCall?.[0])).toContain("path=app.py");
  });

  it("changes scope and requests staged diffs", async () => {
    const fetchMock = installFetch(routes());
    await ready();

    await userEvent.click(screen.getByRole("tab", { name: "Staged" }));
    await waitFor(() => {
      const lastChanges = fetchMock.mock.calls
        .filter(([url]) => String(url).includes("/git/changes"))
        .at(-1);
      expect(String(lastChanges?.[0])).toContain("scope=staged");
    });
  });

  it("selects an untracked file and requests its preview", async () => {
    const fetchMock = installFetch(routes());
    await ready();

    await userEvent.click(screen.getByRole("tab", { name: "Untracked" }));
    await userEvent.click(await screen.findByRole("button", { name: /notes\.txt/ }));
    expect(await screen.findByText("draft")).toBeInTheDocument();
    const lastDiff = fetchMock.mock.calls
      .filter(([url]) => String(url).includes("/git/diff"))
      .at(-1);
    expect(String(lastDiff?.[0])).toContain("scope=untracked");
  });

  it("shows rename information, binary notice and truncation warning", async () => {
    installFetch(routes());
    await ready();

    await userEvent.click(screen.getByText("src/new name.py"));
    expect((await screen.findAllByText(/from src\/old name.py/)).length).toBeGreaterThan(0);
    expect(screen.getByText(/src\/old name.py → src\/new name.py/)).toBeInTheDocument();
    expect(screen.getByText("Diff truncated")).toBeInTheDocument();

    await userEvent.click(screen.getByText("image.bin"));
    expect(await screen.findByText("Binary file")).toBeInTheDocument();
  });

  it("renders a Git unavailable state", async () => {
    installFetch(
      routes({
        status: {
          ...STATUS,
          available: false,
          error_code: "git_not_repository",
          error_message: "This directory is not a usable Git repository.",
        },
      }),
    );
    render(<ChangesView />);

    expect(await screen.findByText("Git is not available for this repository")).toBeInTheDocument();
    expect(screen.getAllByText(/not a usable Git repository/).length).toBeGreaterThan(0);
  });

  it("renders no-changes state", async () => {
    installFetch(routes({ changes: [] }));
    render(<ChangesView />);

    expect(await screen.findByText("No changes in this scope.")).toBeInTheDocument();
  });

  it("shows loading before status resolves", async () => {
    installFetch(routes({ statusPending: true }));
    render(<ChangesView />);

    expect(await screen.findByRole("button", { name: "Refreshing…" })).toBeDisabled();
  });

  it("surfaces a diff error", async () => {
    installFetch(routes({ diffError: true }));
    render(<ChangesView />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/timed out/i);
  });

  it("analyzes changed symbols, dependents, tests and freshness", async () => {
    const fetchMock = installFetch(routes());
    render(<ChangesView />);
    await screen.findAllByText("app.py");

    await userEvent.click(
      screen.getAllByRole("button", { name: "Analyze changes" })[0],
    );

    expect(await screen.findByText("index partially current")).toBeInTheDocument();
    expect(screen.getByText(/1 stale file/)).toBeInTheDocument();
    expect(screen.getByText("provisional")).toBeInTheDocument();
    expect((await screen.findAllByText("core.py")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("calculate").length).toBeGreaterThan(0);
    expect(screen.getAllByText("a.py").length).toBeGreaterThan(0);
    expect(screen.getAllByText("tests/test_core.py").length).toBeGreaterThan(0);
    expect(screen.getAllByText("discovered").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Refresh analysis" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Re-index" })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Open Architecture map/ }),
    ).toHaveAttribute("href", "/architecture?repo=1");
    expect(
      screen.getByText(/A static import is not a runtime call/),
    ).toBeInTheDocument();

    const impactCall = fetchMock.mock.calls.find(([url]) =>
      String(url).includes("/change-impact"),
    );
    expect(String(impactCall?.[0])).toContain("max_changed_files=200");

    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(
      await screen.findByText(/Git changes were refreshed after this impact analysis/),
    ).toBeInTheDocument();
  });

  it("labels stale analysis as provisional", async () => {
    const stale = {
      ...CHANGE_IMPACT,
      freshness: {
        ...CHANGE_IMPACT.freshness,
        state: "stale",
        message: "The repository is being re-indexed.",
      },
      summary: {
        ...CHANGE_IMPACT.summary,
        freshness_state: "stale",
        impact_verified: false,
      },
    };
    installFetch(routes({ changeImpact: stale }));
    render(<ChangesView />);
    await screen.findAllByText("app.py");

    await userEvent.click(
      screen.getAllByRole("button", { name: "Analyze changes" })[0],
    );

    expect(await screen.findByText("index stale")).toBeInTheDocument();
    expect(screen.getByText("The repository is being re-indexed.")).toBeInTheDocument();
    expect(screen.getByText("provisional")).toBeInTheDocument();
  });
});
