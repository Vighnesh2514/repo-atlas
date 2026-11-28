import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";
import { installFetch, jsonResponse, repositoryFixture } from "./mock-api";

const REPOSITORIES = [
  repositoryFixture(),
  repositoryFixture({ id: 2, name: "second-repo" }),
];

function installRepositoryList() {
  installFetch([
    (url) => {
      const parsed = new URL(url, "http://local");
      if (parsed.pathname === "/api/v1/repos") {
        return jsonResponse({ repositories: REPOSITORIES, total: 2 });
      }
      return undefined;
    },
  ]);
}

describe("useRepositorySelection", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("persists the selected repository across remounts", async () => {
    installRepositoryList();
    const first = renderHook(() => useRepositorySelection());
    await waitFor(() => expect(first.result.current.repository?.id).toBe(1));

    act(() => first.result.current.selectRepository(2));
    await waitFor(() =>
      expect(window.localStorage.getItem("repoatlas.selected-repository")).toBe("2"),
    );
    first.unmount();

    const second = renderHook(() => useRepositorySelection());
    await waitFor(() => expect(second.result.current.repository?.id).toBe(2));
  });

  it("gives a URL repository preference over the stored selection", async () => {
    window.localStorage.setItem("repoatlas.selected-repository", "2");
    installRepositoryList();

    const { result } = renderHook(() => useRepositorySelection(1));

    await waitFor(() => expect(result.current.repository?.id).toBe(1));
    await waitFor(() =>
      expect(window.localStorage.getItem("repoatlas.selected-repository")).toBe("1"),
    );
  });
});
