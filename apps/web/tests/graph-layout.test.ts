import { describe, expect, it } from "vitest";

import { layoutGraph, NODE_WIDTH, X_GAP } from "@/lib/graph/layout";
function node(id: number, path: string) {
  return { id, path };
}

describe("layoutGraph", () => {
  it("places a dependency chain in successive layers", () => {
    const positions = layoutGraph(
      [node(1, "a.ts"), node(2, "b.ts"), node(3, "c.ts")],
      [
        { source: 1, target: 2 },
        { source: 2, target: 3 },
      ],
    );

    expect(positions.get(1)?.layer).toBe(0);
    expect(positions.get(2)?.layer).toBe(1);
    expect(positions.get(3)?.layer).toBe(2);
    expect(positions.get(1)?.y).toBe(0);
    expect(positions.get(3)?.y).toBeGreaterThan(positions.get(2)?.y ?? 0);
  });

  it("keeps cycles deterministic instead of hanging", () => {
    const positions = layoutGraph(
      [node(1, "a.ts"), node(2, "b.ts")],
      [
        { source: 1, target: 2 },
        { source: 2, target: 1 },
      ],
    );

    expect(positions.get(1)?.layer).toBe(positions.get(2)?.layer);
    expect(positions.size).toBe(2);
  });

  it("places nodes outside cycles below the resolved layers", () => {
    const positions = layoutGraph(
      [node(1, "x.ts"), node(2, "y.ts"), node(3, "a.ts"), node(4, "b.ts")],
      [
        { source: 1, target: 2 },
        { source: 3, target: 4 },
        { source: 4, target: 3 },
      ],
    );

    expect(positions.get(1)?.layer).toBe(0);
    expect(positions.get(2)?.layer).toBe(1);
    expect(positions.get(3)?.layer).toBe(2);
    expect(positions.get(4)?.layer).toBe(2);
  });

  it("handles isolated nodes and empty graphs", () => {
    const positions = layoutGraph([node(1, "solo.ts")], []);
    expect(positions.get(1)?.layer).toBe(0);
    expect(positions.get(1)?.y).toBe(0);
    expect(positions.get(1)?.x).toBe(-NODE_WIDTH / 2);
    expect(layoutGraph([], []).size).toBe(0);
  });

  it("is deterministic and independent of input order", () => {
    const nodes = [node(1, "a.ts"), node(2, "b.ts"), node(3, "c.ts")];
    const edges = [{ source: 1, target: 2 }];
    const forward = layoutGraph(nodes, edges);
    const reversed = layoutGraph([...nodes].reverse(), [...edges].reverse());

    expect([...forward.entries()]).toEqual([...reversed.entries()]);
  });

  it("spreads siblings horizontally without overlap", () => {
    const positions = layoutGraph(
      [node(1, "a.ts"), node(2, "b.ts"), node(3, "c.ts")],
      [
        { source: 1, target: 2 },
        { source: 1, target: 3 },
      ],
    );

    const first = positions.get(2);
    const second = positions.get(3);
    expect(first?.layer).toBe(1);
    expect(second?.layer).toBe(1);
    expect(Math.abs((second?.x ?? 0) - (first?.x ?? 0))).toBeGreaterThanOrEqual(NODE_WIDTH + X_GAP - 1);
  });

  it("wraps wide layers into additional rows", () => {
    const nodes = Array.from({ length: 12 }, (_, index) =>
      node(index + 1, `file-${index}.ts`),
    );
    const positions = layoutGraph(nodes, []);
    const rows = new Set([...positions.values()].map((position) => position.y));

    expect(rows.size).toBe(2);
    expect(positions.size).toBe(12);
  });
});
