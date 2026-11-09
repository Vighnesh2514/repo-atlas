import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CodeViewer } from "@/components/code/code-viewer";
import { installFetch, jsonResponse } from "./mock-api";

const FILE = {
  repo_id: 1,
  path: "src/app.ts",
  name: "app.ts",
  language: "typescript",
  extension: ".ts",
  size_bytes: 42,
  line_count: 3,
  content: "export function run() {\n  return 1;\n}",
};

describe("CodeViewer", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders highlighted code with line numbers and metadata", async () => {
    installFetch([(url) => (url.includes("/file?") ? jsonResponse(FILE) : undefined)]);

    const { container } = render(<CodeViewer repoId={1} path="src/app.ts" />);

    await waitFor(() => expect(container.textContent).toContain("export function run()"));
    expect(container.textContent).toContain("typescript");
    expect(container.textContent).toContain("Read-only");

    const gutter = container.querySelectorAll("span.sticky");
    expect(Array.from(gutter).map((node) => node.textContent)).toEqual(["1", "2", "3"]);
  });

  it("shows an error and recovers on retry", async () => {
    let calls = 0;
    installFetch([
      (url) => {
        if (!url.includes("/file?")) {
          return undefined;
        }
        calls += 1;
        return calls === 1
          ? jsonResponse(
              { error: { code: "binary_file", message: "Binary files are not displayed." } },
              415,
            )
          : jsonResponse(FILE);
      },
    ]);

    render(<CodeViewer repoId={1} path="src/app.ts" />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/binary files/i);

    await userEvent.click(screen.getByRole("button", { name: /retry/i }));

    await waitFor(() => {
      expect(document.body.textContent).toContain("export function run()");
    });
  });

  it("shows the empty state without a path", () => {
    installFetch([]);
    render(<CodeViewer repoId={1} path="" />);

    expect(screen.getByText("No file selected")).toBeInTheDocument();
  });
});
