/**
 * Deterministic layered layout for the architecture graph.
 *
 * Edges point from importer to imported file. Roots (no incoming imports) are
 * placed on the first row; each dependency is pushed one row below its longest
 * importing path. Cycles cannot be topologically ordered, so their remaining
 * nodes are grouped into one extra row — still deterministic and readable.
 */

export interface LayoutNodeInput {
  id: number;
  path: string;
}

export interface LayoutEdgeInput {
  source: number;
  target: number;
}

export interface LayoutPosition {
  x: number;
  y: number;
  layer: number;
}

export const NODE_WIDTH = 190;
export const NODE_HEIGHT = 96;
export const X_GAP = 44;
export const Y_GAP = 92;
export const MAX_PER_ROW = 10;

export function layoutGraph(
  nodes: LayoutNodeInput[],
  edges: LayoutEdgeInput[],
): Map<number, LayoutPosition> {
  const pathById = new Map<number, string>();
  for (const node of nodes) {
    pathById.set(node.id, node.path);
  }
  const ids = [...pathById.keys()].sort((a, b) =>
    (pathById.get(a) ?? "").localeCompare(pathById.get(b) ?? ""),
  );
  const valid = new Set(ids);

  const outgoing = new Map<number, number[]>();
  const indegree = new Map<number, number>();
  for (const id of ids) {
    outgoing.set(id, []);
    indegree.set(id, 0);
  }

  const sortedEdges = [...edges].sort((a, b) => a.source - b.source || a.target - b.target);
  for (const edge of sortedEdges) {
    if (!valid.has(edge.source) || !valid.has(edge.target)) {
      continue;
    }
    outgoing.get(edge.source)?.push(edge.target);
    indegree.set(edge.target, (indegree.get(edge.target) ?? 0) + 1);
  }

  const layer = new Map<number, number>(ids.map((id) => [id, 0]));
  const processed = new Set<number>();
  const queue = ids.filter((id) => (indegree.get(id) ?? 0) === 0);

  while (queue.length > 0) {
    queue.sort((a, b) => (pathById.get(a) ?? "").localeCompare(pathById.get(b) ?? ""));
    const current = queue.shift();
    if (current === undefined) {
      break;
    }
    processed.add(current);
    for (const target of outgoing.get(current) ?? []) {
      layer.set(target, Math.max(layer.get(target) ?? 0, (layer.get(current) ?? 0) + 1));
      const remaining = (indegree.get(target) ?? 0) - 1;
      indegree.set(target, remaining);
      if (remaining === 0) {
        queue.push(target);
      }
    }
  }

  const residual = ids.filter((id) => !processed.has(id));
  if (residual.length > 0) {
    const maxLayer = processed.size > 0 ? Math.max(...[...processed].map((id) => layer.get(id) ?? 0)) : -1;
    for (const id of residual) {
      layer.set(id, maxLayer + 1);
    }
  }

  const byLayer = new Map<number, number[]>();
  for (const id of ids) {
    const value = layer.get(id) ?? 0;
    const group = byLayer.get(value) ?? [];
    group.push(id);
    byLayer.set(value, group);
  }

  const positions = new Map<number, LayoutPosition>();
  const orderedLayers = [...byLayer.entries()].sort((a, b) => a[0] - b[0]);
  let rowTop = 0;

  for (const [value, group] of orderedLayers) {
    group.sort((a, b) => (pathById.get(a) ?? "").localeCompare(pathById.get(b) ?? ""));
    const rows: number[][] = [];
    for (let index = 0; index < group.length; index += MAX_PER_ROW) {
      rows.push(group.slice(index, index + MAX_PER_ROW));
    }

    rows.forEach((row, rowIndex) => {
      const totalWidth = row.length * NODE_WIDTH + Math.max(0, row.length - 1) * X_GAP;
      row.forEach((id, index) => {
        positions.set(id, {
          x: index * (NODE_WIDTH + X_GAP) - totalWidth / 2,
          y: rowTop + rowIndex * (NODE_HEIGHT + Y_GAP),
          layer: value,
        });
      });
    });

    rowTop += Math.max(1, rows.length) * (NODE_HEIGHT + Y_GAP);
  }

  return positions;
}
