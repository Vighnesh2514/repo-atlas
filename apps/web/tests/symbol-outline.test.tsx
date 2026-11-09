import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SymbolOutline } from "@/components/explorer/symbol-outline";
import { installFetch, jsonResponse } from "./mock-api";

const SYMBOLS = [
  {
    id: 1,
    repo_id: 1,
    file_id: 1,
    file_path: "src/user.ts",
    parent_id: null,
    name: "UserService",
    qualname: "UserService",
    kind: "class",
    start_line: 3,
    start_col: 1,
    end_line: 20,
    end_col: 2,
    signature: "export class UserService {",
    is_exported: true,
    visibility: "public",
    parameters: [],
    language: "typescript",
    doc: null,
  },
  {
    id: 2,
    repo_id: 1,
    file_id: 1,
    file_path: "src/user.ts",
    parent_id: 1,
    name: "find",
    qualname: "UserService.find",
    kind: "method",
    start_line: 6,
    start_col: 3,
    end_line: 9,
    end_col: 4,
    signature: "find(id: string) {",
    is_exported: false,
    visibility: "public",
    parameters: ["id"],
    language: "typescript",
    doc: null,
  },
  {
    id: 3,
    repo_id: 1,
    file_id: 1,
    file_path: "src/user.ts",
    parent_id: null,
    name: "createUser",
    qualname: "createUser",
    kind: "function",
    start_line: 22,
    start_col: 1,
    end_line: 25,
    end_col: 2,
    signature: "export function createUser() {",
    is_exported: true,
    visibility: "public",
    parameters: [],
    language: "typescript",
    doc: null,
  },
];

function symbolPayload(symbols = SYMBOLS) {
  return {
    repo_id: 1,
    file: {
      path: "src/user.ts",
      parse_status: "ok",
      parse_error: null,
      symbol_count: symbols.length,
      import_count: 2,
    },
    total: symbols.length,
    symbols,
  };
}

describe("SymbolOutline", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders nested symbols and parse status", async () => {
    installFetch([
      (url) =>
        url.includes("/symbols") ? jsonResponse(symbolPayload()) : undefined,
    ]);

    render(<SymbolOutline repoId={1} path="src/user.ts" onSelect={vi.fn()} />);

    expect(await screen.findByText("UserService")).toBeInTheDocument();
    expect(screen.getByText("find")).toBeInTheDocument();
    expect(screen.getByText("createUser")).toBeInTheDocument();
    expect(screen.getByText("Parsed")).toBeInTheDocument();
    expect(screen.getByText("3 symbols")).toBeInTheDocument();
  });

  it("navigates to a symbol range on click", async () => {
    const selected = vi.fn();
    installFetch([
      (url) =>
        url.includes("/symbols") ? jsonResponse(symbolPayload()) : undefined,
    ]);

    render(<SymbolOutline repoId={1} path="src/user.ts" onSelect={selected} />);
    await screen.findByText("find");

    await userEvent.click(screen.getByRole("button", { name: /find/ }));

    expect(selected).toHaveBeenCalledWith({
      file_path: "src/user.ts",
      start_line: 6,
      end_line: 9,
    });
  });

  it("searches symbols across the repository", async () => {
    const selected = vi.fn();
    installFetch([
      (url) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname !== "/api/v1/repos/1/symbols") {
          return undefined;
        }
        const query = parsed.searchParams.get("q");
        if (query === "create") {
          return jsonResponse(symbolPayload([SYMBOLS[2]]));
        }
        return jsonResponse(symbolPayload());
      },
    ]);

    render(<SymbolOutline repoId={1} path="src/user.ts" onSelect={selected} />);
    await screen.findByText("UserService");

    await userEvent.type(
      screen.getByLabelText(/search repository symbols/i),
      "create",
    );

    expect(await screen.findByText("createUser")).toBeInTheDocument();
    expect(screen.getByText("src/user.ts:22")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /createUser/ }));

    await waitFor(() =>
      expect(selected).toHaveBeenCalledWith({
        file_path: "src/user.ts",
        start_line: 22,
        end_line: 25,
      }),
    );
  });

  it("shows parse error status and retry", async () => {
    let calls = 0;
    installFetch([
      (url) => {
        if (!url.includes("/symbols")) {
          return undefined;
        }
        calls += 1;
        if (calls === 1) {
          return jsonResponse(
            { error: { code: "boom", message: "Symbols unavailable." } },
            500,
          );
        }
        return jsonResponse(symbolPayload());
      },
    ]);

    render(<SymbolOutline repoId={1} path="src/user.ts" onSelect={vi.fn()} />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/symbols unavailable/i);
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("UserService")).toBeInTheDocument();
  });
});
