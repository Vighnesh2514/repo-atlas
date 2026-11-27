"use client";

import "@xyflow/react/dist/style.css";

import {
  Background,
  MarkerType,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import { useEffect, useMemo } from "react";

import { FileNode, type FileNodeData } from "@/components/architecture/file-node";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import type { ImpactEdge, ImpactNode, ImpactReport } from "@/lib/api/impact";
import { layoutGraph, NODE_HEIGHT, NODE_WIDTH } from "@/lib/graph/layout";

const nodeTypes = { file: FileNode };

const EDGE_COLOR: Record<string, string> = {
  verified: "#46536a",
  estimated: "#8a7440",
};

type ImpactFlowNode = Node<FileNodeData, "file">;
type ImpactFlowEdge = Edge<{ edge: ImpactEdge } & Record<string, unknown>>;

function ImpactCanvas({
  report,
  selectedNodeId,
  onSelectNode,
}: {
  report: ImpactReport;
  selectedNodeId: number | null;
  onSelectNode: (node: ImpactNode) => void;
}) {
  const { fitView, zoomIn, zoomOut } = useReactFlow();

  const positions = useMemo(
    () =>
      layoutGraph(
        report.nodes.map((node) => ({ id: node.id, path: node.path })),
        report.edges.map((edge) => ({ source: edge.source, target: edge.target })),
      ),
    [report.nodes, report.edges],
  );

  const flowNodes = useMemo<ImpactFlowNode[]>(
    () =>
      report.nodes.map((node) => ({
        id: String(node.id),
        type: "file",
        position: positions.get(node.id) ?? { x: 0, y: 0 },
        data: {
          node,
          showUnresolved: false,
          impact: {
            depth: node.depth,
            direct: node.direct,
            isTest: node.is_test,
            score: node.score,
            inCycle: node.in_cycle,
          },
        },
        selected: node.id === selectedNodeId,
        width: NODE_WIDTH,
        height: NODE_HEIGHT,
        measured: { width: NODE_WIDTH, height: NODE_HEIGHT },
        handles: [
          {
            type: "target",
            position: Position.Top,
            x: NODE_WIDTH / 2,
            y: 0,
            width: 6,
            height: 6,
          },
          {
            type: "source",
            position: Position.Bottom,
            x: NODE_WIDTH / 2,
            y: NODE_HEIGHT,
            width: 6,
            height: 6,
          },
        ],
        style: { width: NODE_WIDTH, height: NODE_HEIGHT },
      })),
    [report.nodes, positions, selectedNodeId],
  );

  const flowEdges = useMemo<ImpactFlowEdge[]>(
    () =>
      report.edges.map((edge) => {
        const color = EDGE_COLOR[edge.confidence] ?? EDGE_COLOR.estimated;
        return {
          id: edge.id,
          source: String(edge.source),
          target: String(edge.target),
          type: "smoothstep",
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color,
            width: 15,
            height: 15,
          },
          style: {
            stroke: color,
            strokeWidth: edge.import_count > 1 ? 1.6 : 1.1,
            strokeOpacity: edge.impact_role === "context" ? 0.45 : 1,
            strokeDasharray:
              edge.impact_role === "context"
                ? "2 3"
                : edge.confidence === "estimated"
                  ? "4 4"
                  : undefined,
          },
          label:
            edge.import_count > 1
              ? `${edge.import_count} imports${edge.impact_role === "context" ? " · context" : ""}`
              : undefined,
          labelStyle: { fill: "#9aa5b7", fontSize: 9 },
          labelBgStyle: { fill: "#0f1319", fillOpacity: 0.85 },
          data: { edge },
        };
      }),
    [report.edges],
  );

  const dataKey = `${report.generation}:${report.path}:${report.nodes.length}`;

  useEffect(() => {
    fitView({ padding: 0.2, duration: 200 });
  }, [dataKey, fitView]);

  return (
    <div className="relative h-full min-h-[360px]">
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        nodeTypes={nodeTypes}
        onNodeClick={(_, node) => {
          const item = report.nodes.find((candidate) => String(candidate.id) === node.id);
          if (item) {
            onSelectNode(item);
          }
        }}
        minZoom={0.05}
        maxZoom={2}
        nodesConnectable={false}
        proOptions={{ hideAttribution: true }}
        className="[&_.react-flow__attribution]:hidden"
      >
        <Background gap={26} size={1} color="#1b2230" />
      </ReactFlow>

      <div className="pointer-events-none absolute bottom-2 left-2 rounded border border-line bg-surface/90 px-2 py-1.5 text-[9px] text-ink-faint">
        <div className="flex items-center gap-1.5">
          <span aria-hidden="true" className="h-px w-4 bg-[#46536a]" />
          propagation edge
        </div>
        <div className="mt-0.5 flex items-center gap-1.5">
          <span aria-hidden="true" className="h-px w-4 border-t border-dashed border-[#8a7440]" />
          contextual dependency
        </div>
      </div>

      <div className="absolute right-2 top-2 flex items-center gap-1">
        <Button
          variant="ghost"
          size="sm"
          aria-label="Zoom in impact graph"
          onClick={() => zoomIn()}
        >
          <Icon name="plus" className="size-3.5" />
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label="Zoom out impact graph"
          onClick={() => zoomOut()}
        >
          <Icon name="minus" className="size-3.5" />
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label="Fit impact graph"
          onClick={() => fitView({ padding: 0.2 })}
        >
          <Icon name="frame" className="size-3.5" />
        </Button>
      </div>
    </div>
  );
}

export function ImpactGraph(props: {
  report: ImpactReport;
  selectedNodeId: number | null;
  onSelectNode: (node: ImpactNode) => void;
}) {
  return (
    <ReactFlowProvider>
      <ImpactCanvas {...props} />
    </ReactFlowProvider>
  );
}
