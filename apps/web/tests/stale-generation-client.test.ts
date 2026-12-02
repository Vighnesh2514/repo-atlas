import { describe, expect, it } from "vitest";

import { ApiError, isStaleGeneration } from "@/lib/api/client";
import { fetchGraphNode, fetchNeighborhood } from "@/lib/api/graph";
import { fetchImpact } from "@/lib/api/impact";
import { installFetch, jsonResponse } from "./mock-api";

function captureRequests(): string[] {
  const urls: string[] = [];
  installFetch([
    (url: string) => {
      urls.push(String(url));
      return jsonResponse({ error: { code: "boom", message: "boom" } }, 500);
    },
  ]);
  return urls;
}

describe("generation propagation", () => {
  it("sends the generation with symbol impact requests", async () => {
    const urls = captureRequests();

    await expect(
      fetchImpact(1, "core.py", { symbolId: 10, generation: 3 }),
    ).rejects.toBeTruthy();

    const url = new URL(urls[0], "http://local");
    expect(url.searchParams.get("symbol_id")).toBe("10");
    expect(url.searchParams.get("generation")).toBe("3");
  });

  it("omits the generation when none is known", async () => {
    const urls = captureRequests();

    await expect(fetchImpact(1, "core.py", { symbolId: 10 })).rejects.toBeTruthy();

    expect(new URL(urls[0], "http://local").searchParams.has("generation")).toBe(false);
  });

  it("sends the generation with graph node and neighborhood requests", async () => {
    const urls = captureRequests();

    await expect(fetchGraphNode(1, 2, { generation: 7 })).rejects.toBeTruthy();
    await expect(fetchNeighborhood(1, 2, { generation: 7, depth: 2 })).rejects.toBeTruthy();

    const node = new URL(urls[0], "http://local");
    const neighborhood = new URL(urls[1], "http://local");
    expect(node.pathname).toBe("/api/v1/repos/1/graph/nodes/2");
    expect(node.searchParams.get("generation")).toBe("7");
    expect(neighborhood.pathname).toBe("/api/v1/repos/1/graph/neighborhood");
    expect(neighborhood.searchParams.get("file_id")).toBe("2");
    expect(neighborhood.searchParams.get("generation")).toBe("7");
  });

  it("omits the generation on graph requests when none is known", async () => {
    const urls = captureRequests();

    await expect(fetchGraphNode(1, 2)).rejects.toBeTruthy();

    expect(new URL(urls[0], "http://local").searchParams.has("generation")).toBe(false);
  });

  it("recognises only stale-generation conflicts", () => {
    expect(
      isStaleGeneration(new ApiError("stale", { status: 409, code: "stale_generation" })),
    ).toBe(true);
    expect(isStaleGeneration(new ApiError("other", { status: 409, code: "other" }))).toBe(false);
    expect(
      isStaleGeneration(new ApiError("server", { status: 500, code: "stale_generation" })),
    ).toBe(false);
    expect(isStaleGeneration(new Error("plain"))).toBe(false);
  });
});
