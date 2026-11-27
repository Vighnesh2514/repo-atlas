import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ExplorerView } from "@/components/explorer/explorer-view";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

const nav = vi.hoisted(() => ({
  replace: vi.fn(),
  params: new URLSearchParams("repo=1"),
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

const TREE_ROOT = {
  repo_id: 1,
  path: "",
  indexed: true,
  entries: [
    {
      type: "directory",
      name: "src",
      path: "src",
      file_count: 1,
      directory_count: 0,
      child_count: 1,
    },
    {
      type: "file",
      name: "README.md",
      path: "README.md",
      size_bytes: 20,
      ext: ".md",
      language: null,
      parse_status: "skipped",
      skip_reason: "unsupported",
    },
  ],
};

const TREE_SRC = {
  repo_id: 1,
  path: "src",
  indexed: true,
  entries: [
    {
      type: "file",
      name: "app.ts",
      path: "src/app.ts",
      size_bytes: 42,
      ext: ".ts",
      language: "typescript",
      parse_status: "pending",
      skip_reason: null,
    },
  ],
};

const FILE_CONTENT = {
  repo_id: 1,
  path: "src/app.ts",
  name: "app.ts",
  language: "typescript",
  extension: ".ts",
  size_bytes: 42,
  line_count: 3,
  content: "export function run() {\n  return 1;\n}\n",
  parse_status: "ok",
  parse_error: null,
  symbol_count: 1,
  import_count: 0,
};

function defaultRoutes(url: string) {
  const parsed = new URL(url, "http://local");

  if (parsed.pathname === "/api/v1/repos") {
    return jsonResponse({ repositories: [repositoryFixture()], total: 1 });
  }
  if (parsed.pathname === "/api/v1/repos/1/tree") {
    const path = parsed.searchParams.get("path") ?? "";
    if (path === "") {
      return jsonResponse(TREE_ROOT);
    }
    if (path === "src") {
      return jsonResponse(TREE_SRC);
    }
    return jsonResponse({ error: { code: "directory_not_found", message: "Missing." } }, 404);
  }
  if (parsed.pathname === "/api/v1/repos/1/file") {
    return jsonResponse(FILE_CONTENT);
  }
  if (parsed.pathname === "/api/v1/repos/1/symbols") {
    return jsonResponse({
      repo_id: 1,
      file: {
        path: parsed.searchParams.get("path") ?? "",
        parse_status: "ok",
        parse_error: null,
        symbol_count: 2,
        import_count: 0,
      },
      total: 2,
      symbols: [
        {
          id: 10,
          repo_id: 1,
          file_id: 1,
          file_path: "src/app.ts",
          parent_id: null,
          name: "run",
          qualname: "run",
          kind: "function",
          start_line: 1,
          start_col: 1,
          end_line: 3,
          end_col: 2,
          signature: "export function run() {",
          is_exported: true,
          visibility: "public",
          parameters: [],
          language: "typescript",
          doc: null,
        },
        {
          id: 11,
          repo_id: 1,
          file_id: 1,
          file_path: "src/app.ts",
          parent_id: 10,
          name: "normalize",
          qualname: "run.normalize",
          kind: "function",
          start_line: 2,
          start_col: 3,
          end_line: 2,
          end_col: 20,
          signature: "function normalize() {}",
          is_exported: false,
          visibility: "public",
          parameters: [],
          language: "typescript",
          doc: null,
        },
      ],
    });
  }
  return undefined;
}

describe("ExplorerView", () => {
  beforeEach(() => {
    nav.params = new URLSearchParams("repo=1");
    nav.replace.mockClear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders the repository tree and expands folders", async () => {
    installFetch([(url) => defaultRoutes(url)]);

    render(<ExplorerView />);

    expect(await screen.findByRole("option", { name: "sample-repo" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /^src/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /README\.md/ })).toBeInTheDocument();
    expect(screen.getByText("No file selected")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /^src/ }));

    expect(await screen.findByRole("button", { name: /app\.ts/ })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /app\.ts/ }));

    await waitFor(() =>
      expect(nav.replace).toHaveBeenCalledWith(
        "/explorer?repo=1&path=src%2Fapp.ts",
        expect.objectContaining({ scroll: false }),
      ),
    );
  });

  it("loads the selected file into the viewer", async () => {
    nav.params = new URLSearchParams("repo=1&path=src%2Fapp.ts");
    installFetch([(url) => defaultRoutes(url)]);

    render(<ExplorerView />);

    await waitFor(() => {
      expect(document.body.textContent).toContain("export function run()");
    });
    expect(document.body.textContent).toContain("Read-only");
    expect(screen.getByRole("link", { name: /analyze impact/i })).toHaveAttribute(
      "href",
      "/impact?repo=1&path=src%2Fapp.ts",
    );
  });

  it("shows a retryable viewer error", async () => {
    nav.params = new URLSearchParams("repo=1&path=src%2Fapp.ts");
    let fileCalls = 0;

    installFetch([
      (url) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos/1/file") {
          fileCalls += 1;
          if (fileCalls === 1) {
            return jsonResponse(
              { error: { code: "file_too_large", message: "This file exceeds the read limit." } },
              413,
            );
          }
          return jsonResponse(FILE_CONTENT);
        }
        return defaultRoutes(url);
      },
    ]);

    render(<ExplorerView />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/exceeds the read limit/i);

    await userEvent.click(screen.getByRole("button", { name: /retry/i }));

    await waitFor(() => {
      expect(document.body.textContent).toContain("export function run()");
    });
  });

  it("shows the symbol outline and navigates to a symbol range", async () => {
    nav.params = new URLSearchParams("repo=1&path=src%2Fapp.ts");
    installFetch([(url) => defaultRoutes(url)]);

    render(<ExplorerView />);
    await screen.findByRole("option", { name: "sample-repo" });

    await userEvent.click(screen.getByRole("tab", { name: "Symbols" }));

    const runLabel = await screen.findByText("run", { selector: "span.truncate" });
    expect(screen.getByText("normalize", { selector: "span.truncate" })).toBeInTheDocument();
    expect(screen.getAllByText("Parsed").length).toBeGreaterThan(0);

    const runButton = runLabel.closest("button");
    expect(runButton).not.toBeNull();
    await userEvent.click(runButton as HTMLButtonElement);

    await waitFor(() =>
      expect(nav.replace).toHaveBeenCalledWith(
        "/explorer?repo=1&path=src%2Fapp.ts&line=1&endLine=3",
        expect.objectContaining({ scroll: false }),
      ),
    );
  });

  it("highlights the focused symbol range", async () => {
    nav.params = new URLSearchParams("repo=1&path=src%2Fapp.ts&line=2&endLine=3");
    installFetch([(url) => defaultRoutes(url)]);

    render(<ExplorerView />);

    await waitFor(() => {
      expect(document.body.textContent).toContain("export function run()");
    });

    const focused = document.querySelector('[data-line="2"]');
    const outside = document.querySelector('[data-line="1"]');
    expect(focused?.className).toContain("bg-accent/10");
    expect(outside?.className).not.toContain("bg-accent/10");
  });
});
