import type { ReactNode } from "react";
import { vi } from "vitest";

export const flowControls = {
  zoomIn: vi.fn(),
  zoomOut: vi.fn(),
  fitView: vi.fn(),
  setViewport: vi.fn(),
};

export function resetFlowControls() {
  for (const spy of Object.values(flowControls)) {
    spy.mockClear();
  }
}

export const MarkerType = { ArrowClosed: "arrowclosed" };
export const Position = { Top: "top", Bottom: "bottom" };

export function Handle() {
  return null;
}

export function Background() {
  return null;
}

export function ReactFlowProvider({ children }: { children?: ReactNode }) {
  return <>{children}</>;
}

export function useReactFlow() {
  return flowControls;
}

interface MockNode {
  id: string;
  data: { node: { name: string; path: string } };
  selected?: boolean;
}

interface MockEdge {
  id: string;
  data?: { edge: { source_path: string; target_path: string } };
  selected?: boolean;
}

export function ReactFlow({
  nodes = [],
  edges = [],
  onNodeClick,
  onEdgeClick,
}: {
  nodes?: MockNode[];
  edges?: MockEdge[];
  onNodeClick?: (event: unknown, node: MockNode) => void;
  onEdgeClick?: (event: unknown, edge: MockEdge) => void;
}) {
  return (
    <div data-testid="react-flow">
      {nodes.map((node) => (
        <button
          key={node.id}
          type="button"
          data-testid={`node-${node.id}`}
          onClick={() => onNodeClick?.({}, node)}
        >
          {node.data.node.name}
        </button>
      ))}
      {edges.map((edge) => (
        <button
          key={edge.id}
          type="button"
          data-testid={`edge-${edge.id}`}
          onClick={() => onEdgeClick?.({}, edge)}
        >
          {edge.data?.edge.source_path} → {edge.data?.edge.target_path}
        </button>
      ))}
    </div>
  );
}
