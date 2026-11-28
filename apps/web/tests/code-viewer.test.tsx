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
  parse_status: "ok",
  parse_error: null,
  symbol_count: 1,
  import_count: 0,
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
    expect(container.textContent).toContain("Parsed");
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

  it("highlights a focused symbol range", async () => {
    installFetch([(url) => (url.includes("/file?") ? jsonResponse(FILE) : undefined)]);

    const { container } = render(
      <CodeViewer repoId={1} path="src/app.ts" focusLine={2} focusEndLine={3} />,
    );

    await waitFor(() => expect(container.textContent).toContain("export function run()"));

    const lineTwo = container.querySelector('[data-line="2"]');
    const lineOne = container.querySelector('[data-line="1"]');
    expect(lineTwo?.className).toContain("bg-accent/10");
    expect(lineOne?.className).not.toContain("bg-accent/10");
  });

  it("surfaces a parse failure badge", async () => {
    installFetch([
      (url) =>
        url.includes("/file?")
          ? jsonResponse({
              ...FILE,
              parse_status: "failed",
              parse_error: "Syntax errors in file.",
            })
          : undefined,
    ]);

    const { container } = render(<CodeViewer repoId={1} path="src/app.ts" />);

    await waitFor(() => expect(container.textContent).toContain("Parse failed"));
    expect(container.querySelector('[title="Syntax errors in file."]')).not.toBeNull();
  });

  it("explains unsupported file types without pretending they are parsed", async () => {
    installFetch([
      (url) =>
        url.includes("/file?")
          ? jsonResponse({
              ...FILE,
              language: null,
              extension: ".bin.txt",
              parse_status: "skipped",
              symbol_count: 0,
            })
          : undefined,
    ]);

    render(<CodeViewer repoId={1} path="notes.bin.txt" />);

    expect(
      await screen.findByText(/not parsed into symbols or dependencies/i),
    ).toBeInTheDocument();
  });
});
