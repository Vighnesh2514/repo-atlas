import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DirectoryPicker } from "@/components/repositories/directory-picker";
import { installFetch, jsonResponse } from "./mock-api";

describe("DirectoryPicker", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("starts at home and selects a folder", async () => {
    const selected: string[] = [];

    installFetch([
      (url) => {
        const parsed = new URL(url, "http://local");

        if (parsed.pathname === "/api/v1/fs/roots") {
          return jsonResponse({
            roots: [{ label: "C:\\", path: "C:\\" }],
            home: "C:\\Users\\panda",
          });
        }

        if (parsed.pathname === "/api/v1/fs/directories") {
          const path = parsed.searchParams.get("path");
          if (path === "C:\\Users\\panda") {
            return jsonResponse({
              path: "C:\\Users\\panda",
              parent: "C:\\Users",
              directories: [{ name: "projects", path: "C:\\Users\\panda\\projects" }],
              truncated: false,
            });
          }
          if (path === "C:\\Users\\panda\\projects") {
            return jsonResponse({
              path: "C:\\Users\\panda\\projects",
              parent: "C:\\Users\\panda",
              directories: [{ name: "my-app", path: "C:\\Users\\panda\\projects\\my-app" }],
              truncated: false,
            });
          }
        }

        return undefined;
      },
    ]);

    render(<DirectoryPicker onClose={vi.fn()} onSelect={(path) => selected.push(path)} />);

    expect(await screen.findByText("projects")).toBeInTheDocument();
    expect(screen.getByText("C:\\Users\\panda")).toBeInTheDocument();

    await userEvent.click(screen.getByText("projects"));

    expect(await screen.findByText("my-app")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /use this folder/i }));

    expect(selected).toEqual(["C:\\Users\\panda\\projects"]);
  });
});
