import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChangesView } from "@/components/changes/changes-view";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

const nav = vi.hoisted(() => ({
  params: new URLSearchParams("repo=1&path=app.py"),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => nav.params,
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

function routes(options: {
  status?: Record<string, unknown>;
  changes?: Record<string, unknown>[];
  diff?: Record<string, unknown>;
  diffError?: boolean;
  statusPending?: boolean;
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
});
