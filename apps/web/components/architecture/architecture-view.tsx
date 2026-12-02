"use client";

import "@xyflow/react/dist/style.css";

import Link from "next/link";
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
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { GraphDetailsPanel } from "@/components/architecture/graph-details";
import { GraphStatsPanel } from "@/components/architecture/graph-stats";
import { FileNode, type FileNodeData } from "@/components/architecture/file-node";
import { RepositorySelector } from "@/components/repositories/repository-selector";
import { RepositoryReadinessNotice } from "@/components/repositories/repository-readiness-notice";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import {
  fetchGraph,
  fetchGraphNode,
  fetchNeighborhood,
  searchGraphNodes,
  type GraphEdge,
  type GraphNode,
  type GraphNodeDetails,
  type GraphNeighborhood,
  type GraphOverview,
} from "@/lib/api/graph";
import { isStaleGeneration } from "@/lib/api/client";
import { errorMessage, formatCount } from "@/lib/format";
import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";
import { layoutGraph, NODE_HEIGHT, NODE_WIDTH } from "@/lib/graph/layout";
import { cn } from "@/lib/utils/cn";

const nodeTypes = { file: FileNode };

const EDGE_COLOR: Record<string, string> = {
  verified: "#46536a",
  estimated: "#8a7440",
};

type GraphFlowNode = Node<FileNodeData, "file">;
type GraphFlowEdge = Edge<{ edge: GraphEdge } & Record<string, unknown>>;

type GraphLoad = { key: string; data?: GraphOverview; error?: string };
type NeighborhoodLoad = { key: string; data: GraphNeighborhood };
type SideTab = "details" | "statistics";
type SearchState = "idle" | "loading" | "done" | "error";

function FilterSelect({
  label,
  value,
  onChange,
  options,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Array<{ value: string; label: string }>;
  placeholder: string;
}) {
  return (
    <label className="flex items-center gap-1.5 text-[11px] text-ink-faint">
      <span className="sr-only">{label}</span>
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        aria-label={label}
        className="h-8 max-w-[190px] rounded-lg border border-line bg-surface px-2 text-[11px] text-ink focus:border-accent/60 focus:outline-none"
      >
        <option value="">{placeholder}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}

function ArchitectureWorkspace() {
  const {
    repositories,
    repository,
    selectRepository,
    loading: reposLoading,
    error: reposError,
    refresh,
  } = useRepositorySelection();
  const repoId = repository?.id ?? null;

  const [directory, setDirectory] = useState("");
  const [language, setLanguage] = useState("");
  const [showUnresolved, setShowUnresolved] = useState(false);
  const [overviewToken, setOverviewToken] = useState(0);

  const filterKey = `${repoId ?? "none"}|${directory}|${language}|${overviewToken}`;
  const [load, setLoad] = useState<GraphLoad | null>(null);

  useEffect(() => {
    if (repoId === null) {
      return;
    }
    let cancelled = false;

    (async () => {
      try {
        const data = await fetchGraph(repoId, {
          directory: directory || undefined,
          language: language || undefined,
        });
        if (!cancelled) {
          setLoad({ key: filterKey, data });
        }
      } catch (caught) {
        if (!cancelled) {
          setLoad({ key: filterKey, error: errorMessage(caught) });
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [repoId, directory, language, filterKey]);

  const overview = load?.key === filterKey ? load.data : undefined;
  const loadError = load?.key === filterKey ? load.error : undefined;
  const loading = repoId !== null && load?.key !== filterKey;

  const [neighborhood, setNeighborhood] = useState<NeighborhoodLoad | null>(null);
  const [expanding, setExpanding] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const neighborhoodActive = neighborhood !== null && neighborhood.key === filterKey;
  const nodes = useMemo(() => {
    if (neighborhoodActive && neighborhood) {
      return neighborhood.data.nodes;
    }
    return overview?.nodes ?? [];
  }, [neighborhoodActive, neighborhood, overview]);
  const edges = useMemo(() => {
    if (neighborhoodActive && neighborhood) {
      return neighborhood.data.edges;
    }
    return overview?.edges ?? [];
  }, [neighborhoodActive, neighborhood, overview]);
  const limited = neighborhoodActive
    ? neighborhood.data.meta.limited
    : overview?.meta.limited ?? false;

  const [selectedNodeId, setSelectedNodeId] = useState<number | null>(null);
  const [selectedEdge, setSelectedEdge] = useState<GraphEdge | null>(null);
  const [sideTab, setSideTab] = useState<SideTab>("statistics");
  const [details, setDetails] = useState<{
    id: number;
    data?: GraphNodeDetails;
    error?: string;
  } | null>(null);

  const detailRequest = useRef(0);
  const searchRequest = useRef(0);

  const [searchText, setSearchText] = useState("");
  const [searchState, setSearchState] = useState<SearchState>("idle");
  const [searchResults, setSearchResults] = useState<GraphNode[]>([]);
  const [searchError, setSearchError] = useState<string | null>(null);

  const { zoomIn, zoomOut, setViewport } = useReactFlow();

  const selectNode = useCallback(
    (node: GraphNode) => {
      if (repoId === null) {
        return;
      }
      const request = detailRequest.current + 1;
      detailRequest.current = request;
      setSelectedNodeId(node.id);
      setSelectedEdge(null);
      setSideTab("details");
      setDetails({ id: node.id });

      (async () => {
        try {
          const data = await fetchGraphNode(repoId, node.id, {
            generation: overview?.generation ?? null,
          });
          if (detailRequest.current === request) {
            setDetails({ id: node.id, data });
          }
        } catch (caught) {
          if (detailRequest.current === request) {
            if (isStaleGeneration(caught)) {
              // The node id belongs to an older graph; never retry it.
              setDetails(null);
              setSelectedNodeId(null);
              setSelectedEdge(null);
              setActionError("The repository index changed. Refreshing the graph.");
              setOverviewToken((value) => value + 1);
            } else {
              setDetails({ id: node.id, error: errorMessage(caught) });
            }
          }
        }
      })();
    },
    [repoId, overview],
  );

  const runSearch = useCallback(
    async (query: string) => {
      if (repoId === null) {
        return;
      }
      const request = searchRequest.current + 1;
      searchRequest.current = request;
      try {
        const results = await searchGraphNodes(repoId, query, 20);
        if (searchRequest.current !== request) {
          return;
        }
        setSearchResults(results);
        setSearchError(null);
        setSearchState("done");
      } catch (caught) {
        if (searchRequest.current !== request) {
          return;
        }
        setSearchError(errorMessage(caught));
        setSearchState("error");
      }
    },
    [repoId],
  );

  useEffect(() => {
    const query = searchText.trim();
    if (query.length < 2) {
      return;
    }
    const timer = setTimeout(() => {
      void runSearch(query);
    }, 300);
    return () => clearTimeout(timer);
  }, [searchText, runSearch]);

  const onSearchChange = (value: string) => {
    setSearchText(value);
    if (value.trim().length < 2) {
      setSearchResults([]);
      setSearchState("idle");
      setSearchError(null);
      return;
    }
    setSearchState("loading");
  };

  const chooseSearchResult = (node: GraphNode) => {
    setSearchText("");
    setSearchResults([]);
    setSearchState("idle");
    if (nodes.some((item) => item.id === node.id)) {
      selectNode(node);
      return;
    }
    if (repoId === null) {
      return;
    }
    void (async () => {
      try {
        const data = await fetchNeighborhood(repoId, node.id, {
          depth: 1,
          generation: overview?.generation ?? null,
        });
        setNeighborhood({ key: filterKey, data });
        selectNode(node);
      } catch (caught) {
        if (isStaleGeneration(caught)) {
          setActionError("The repository index changed. Refreshing the graph.");
          setOverviewToken((value) => value + 1);
        } else {
          setActionError(errorMessage(caught));
        }
      }
    })();
  };

  const expandNeighborhood = useCallback(
    async (fileId: number) => {
      if (repoId === null) {
        return;
      }
      setExpanding(true);
      setActionError(null);
      try {
        const data = await fetchNeighborhood(repoId, fileId, {
          depth: 1,
          direction: "both",
          generation: overview?.generation ?? null,
        });
        setNeighborhood({ key: filterKey, data });
      } catch (caught) {
        if (isStaleGeneration(caught)) {
          setActionError("The repository index changed. Refreshing the graph.");
          setOverviewToken((value) => value + 1);
        } else {
          setActionError(errorMessage(caught));
        }
      } finally {
        setExpanding(false);
      }
    },
    [repoId, filterKey, overview],
  );

  const resetOverview = () => {
    setNeighborhood(null);
    setSelectedNodeId(null);
    setSelectedEdge(null);
    setDetails(null);
    setSideTab("statistics");
    setOverviewToken((value) => value + 1);
  };

  const changeFilter = (apply: () => void) => {
    apply();
    setNeighborhood(null);
    setSelectedNodeId(null);
    setSelectedEdge(null);
    setDetails(null);
    setSideTab("statistics");
  };

  const positions = useMemo(
    () =>
      layoutGraph(
        nodes.map((node) => ({ id: node.id, path: node.path })),
        edges.map((edge) => ({ source: edge.source, target: edge.target })),
      ),
    [nodes, edges],
  );

  const canvasRef = useRef<HTMLDivElement | null>(null);

  const computeFit = useCallback(() => {
    const element = canvasRef.current;
    if (!element || nodes.length === 0) {
      return null;
    }
    const width = element.clientWidth;
    const height = element.clientHeight;
    if (width === 0 || height === 0) {
      return null;
    }

    let minX = Number.POSITIVE_INFINITY;
    let minY = Number.POSITIVE_INFINITY;
    let maxX = Number.NEGATIVE_INFINITY;
    let maxY = Number.NEGATIVE_INFINITY;
    for (const node of nodes) {
      const position = positions.get(node.id);
      if (!position) {
        continue;
      }
      minX = Math.min(minX, position.x);
      minY = Math.min(minY, position.y);
      maxX = Math.max(maxX, position.x + NODE_WIDTH);
      maxY = Math.max(maxY, position.y + NODE_HEIGHT);
    }
    if (!Number.isFinite(minX) || !Number.isFinite(minY)) {
      return null;
    }

    const padding = 48;
    const boundsWidth = Math.max(1, maxX - minX);
    const boundsHeight = Math.max(1, maxY - minY);
    const zoom = Math.max(
      0.05,
      Math.min(
        (width - padding * 2) / boundsWidth,
        (height - padding * 2) / boundsHeight,
        1.2,
      ),
    );
    return {
      x: width / 2 - (minX + boundsWidth / 2) * zoom,
      y: height / 2 - (minY + boundsHeight / 2) * zoom,
      zoom,
    };
  }, [nodes, positions]);

  const fitToGraph = useCallback(() => {
    const viewport = computeFit();
    if (viewport) {
      setViewport(viewport);
    }
  }, [computeFit, setViewport]);

  const focusMostConnected = useCallback(
    (zoom: number) => {
      const element = canvasRef.current;
      if (!element || nodes.length === 0) {
        return false;
      }
      const best = [...nodes].sort(
        (left, right) =>
          right.in_degree + right.out_degree - (left.in_degree + left.out_degree) ||
          left.path.localeCompare(right.path),
      )[0];
      const position = positions.get(best.id);
      if (!position) {
        return false;
      }
      setViewport({
        x: element.clientWidth / 2 - (position.x + NODE_WIDTH / 2) * zoom,
        y: element.clientHeight / 2 - (position.y + NODE_HEIGHT / 2) * zoom,
        zoom,
      });
      return true;
    },
    [nodes, positions, setViewport],
  );

  const flowNodes = useMemo<GraphFlowNode[]>(
    () =>
      nodes.map((node) => ({
        id: String(node.id),
        type: "file",
        position: positions.get(node.id) ?? { x: 0, y: 0 },
        data: { node, showUnresolved },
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
    [nodes, positions, selectedNodeId, showUnresolved],
  );

  const flowEdges = useMemo<GraphFlowEdge[]>(
    () =>
      edges.map((edge) => {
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
            strokeDasharray: edge.confidence === "estimated" ? "4 4" : undefined,
          },
          label: edge.import_count > 1 ? `${edge.import_count} imports` : undefined,
          labelStyle: { fill: "#9aa5b7", fontSize: 9 },
          labelBgStyle: { fill: "#0f1319", fillOpacity: 0.85 },
          data: { edge },
          selected: selectedEdge?.id === edge.id,
        };
      }),
    [edges, selectedEdge],
  );

  const dataToken = neighborhoodActive
    ? `${filterKey}:n:${neighborhood.data.seed.id}`
    : `${filterKey}:o`;

  useEffect(() => {
    if (overview === undefined && !neighborhoodActive) {
      return;
    }
    if (neighborhoodActive) {
      fitToGraph();
      return;
    }
    const fit = computeFit();
    if (fit && fit.zoom < 0.28) {
      focusMostConnected(0.55);
      return;
    }
    fitToGraph();
  }, [dataToken, overview, neighborhoodActive, fitToGraph, computeFit, focusMostConnected]);

  const languageOptions = Object.keys(overview?.statistics.languages ?? {}).sort();
  const directoryOptions = Object.keys(overview?.statistics.directories ?? {})
    .sort()
    .slice(0, 100);

  if (reposLoading && repositories.length === 0) {
    return (
      <Panel className="p-6">
        <Skeleton className="h-9 w-56" />
        <div className="mt-4 grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
          <Skeleton className="h-[420px] w-full" />
          <Skeleton className="h-[420px] w-full" />
        </div>
      </Panel>
    );
  }

  if (reposError) {
    return (
      <Panel className="p-6">
        <p role="alert" className="text-sm text-danger">
          {reposError}
        </p>
        <Button variant="secondary" size="sm" className="mt-4" onClick={() => void refresh()}>
          <Icon name="refresh" className="size-3.5" />
          Try again
        </Button>
      </Panel>
    );
  }

  if (!repository) {
    return (
      <Panel>
        <EmptyState
          icon={<Icon name="graph" className="size-5" />}
          title="No repositories yet"
          description="Import and index a repository to build its architecture map."
          action={
            <Link
              href="/repositories"
              className="inline-flex h-9 items-center gap-2 rounded-lg bg-accent px-3.5 text-[13px] font-medium text-canvas transition-colors hover:bg-accent-strong"
            >
              Go to Repositories
              <Icon name="arrow-right" className="size-3.5" />
            </Link>
          }
        />
      </Panel>
    );
  }

  return (
    <div className="space-y-4">
      <RepositoryReadinessNotice repository={repository} compact />
      <Panel className="p-3">
        <div className="flex flex-wrap items-center gap-2">
          <RepositorySelector
            repositories={repositories}
            value={repository.id}
            onChange={(nextRepoId) => {
              selectRepository(nextRepoId);
              setNeighborhood(null);
              setSelectedNodeId(null);
              setSelectedEdge(null);
              setSideTab("statistics");
            }}
            ariaLabel="Repository"
          />

          <FilterSelect
            label="Language filter"
            value={language}
            onChange={(value) => changeFilter(() => setLanguage(value))}
            options={languageOptions.map((item) => ({ value: item, label: item }))}
            placeholder="All languages"
          />

          <FilterSelect
            label="Folder filter"
            value={directory}
            onChange={(value) => changeFilter(() => setDirectory(value))}
            options={directoryOptions.map((item) => ({
              value: item,
              label: item === "." ? "/ (root)" : item,
            }))}
            placeholder="All folders"
          />

          <div className="relative min-w-[180px] flex-1 sm:max-w-xs">
            <Icon
              name="search"
              className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-faint"
            />
            <input
              value={searchText}
              onChange={(event) => onSearchChange(event.target.value)}
              placeholder="Find a file…"
              aria-label="Search graph nodes"
              spellCheck={false}
              autoComplete="off"
              className="h-8 w-full rounded-lg border border-line bg-canvas pl-8 pr-8 text-[11px] text-ink placeholder:text-ink-faint focus:border-accent/60 focus:outline-none"
            />
            {searchText ? (
              <button
                type="button"
                onClick={() => onSearchChange("")}
                aria-label="Clear graph search"
                className="absolute right-1.5 top-1/2 flex size-5 -translate-y-1/2 items-center justify-center rounded text-ink-faint hover:text-ink"
              >
                <Icon name="close" className="size-3" />
              </button>
            ) : null}

            {searchText.trim().length >= 2 ? (
              <div
                data-testid="graph-search-results"
                className="absolute left-0 right-0 top-9 z-30 max-h-64 overflow-y-auto rounded-lg border border-line bg-surface p-1 shadow-xl shadow-black/40"
              >
                {searchState === "loading" ? (
                  <p className="px-2 py-2 text-[11px] text-ink-faint">Searching…</p>
                ) : null}
                {searchState === "error" ? (
                  <p role="alert" className="px-2 py-2 text-[11px] text-danger">
                    {searchError}
                  </p>
                ) : null}
                {searchState === "done" && searchResults.length === 0 ? (
                  <p className="px-2 py-2 text-[11px] text-ink-faint">No files match.</p>
                ) : null}
                {searchResults.map((node) => (
                  <button
                    key={node.id}
                    type="button"
                    onClick={() => chooseSearchResult(node)}
                    className="block w-full rounded-md px-2 py-1.5 text-left transition-colors hover:bg-surface-raised"
                  >
                    <span className="block truncate text-[11px] text-ink">{node.name}</span>
                    <span className="block truncate font-mono text-[10px] text-ink-faint">
                      {node.path}
                    </span>
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <label className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-line px-2 py-1.5 text-[10px] text-ink-muted">
            <input
              type="checkbox"
              checked={showUnresolved}
              onChange={(event) => setShowUnresolved(event.target.checked)}
              className="size-3 accent-[#7c9cff]"
            />
            Unresolved info
          </label>

          <div className="ml-auto flex items-center gap-1">
            <Button variant="ghost" size="sm" onClick={() => zoomIn()} aria-label="Zoom in">
              <Icon name="plus" className="size-3.5" />
            </Button>
            <Button variant="ghost" size="sm" onClick={() => zoomOut()} aria-label="Zoom out">
              <Icon name="minus" className="size-3.5" />
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => fitToGraph()}
              aria-label="Fit view"
            >
              <Icon name="frame" className="size-3.5" />
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setViewport({ x: 0, y: 0, zoom: 1 })}
              aria-label="Reset view"
            >
              <Icon name="refresh" className="size-3.5" />
            </Button>
          </div>
        </div>

        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[10px] text-ink-faint">
          <span className="flex items-center gap-1.5">
            <span aria-hidden="true" className="h-px w-4 bg-[#46536a]" /> verified
          </span>
          <span className="flex items-center gap-1.5">
            <span aria-hidden="true" className="h-px w-4 border-t border-dashed border-[#8a7440]" />{" "}
            estimated
          </span>
          <span>
            {formatCount(nodes.length)} nodes · {formatCount(edges.length)} edges
          </span>
          {neighborhoodActive ? (
            <button
              type="button"
              onClick={resetOverview}
              className="inline-flex items-center gap-1 text-accent hover:text-accent-strong"
            >
              <Icon name="arrow-left" className="size-3" />
              Back to overview
            </button>
          ) : null}
          <span className="ml-auto">Only resolved local imports are drawn</span>
        </div>
      </Panel>

      {actionError ? (
        <p
          role="alert"
          className="rounded-panel border border-danger/30 bg-danger/10 px-4 py-2.5 text-xs text-danger"
        >
          {actionError}
        </p>
      ) : null}

      {limited ? (
        <p
          role="status"
          className="flex gap-2 rounded-panel border border-warn/25 bg-warn/10 px-4 py-2.5 text-[11px] leading-relaxed text-warn"
        >
          <Icon name="alert" className="mt-0.5 size-3.5 shrink-0" />
          <span>
            <strong className="font-medium">Graph limited.</strong>{" "}
            {neighborhoodActive
              ? neighborhood?.data.meta.suggestion ??
                "Narrow the neighborhood or reduce the depth."
              : overview?.meta.suggestion ??
                "Narrow by folder or language to see more relationships."}
          </span>
        </p>
      ) : null}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
        <Panel ref={canvasRef} className="relative h-[72vh] min-h-[500px] overflow-hidden">
          {loading ? (
            <div className="flex h-full items-center justify-center">
              <span className="sr-only">Loading graph</span>
              <div className="w-64 space-y-3">
                <Skeleton className="h-4 w-2/3" />
                <Skeleton className="h-24 w-full" />
                <Skeleton className="h-4 w-1/2" />
              </div>
            </div>
          ) : loadError ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
              <p role="alert" className="text-sm text-danger">
                {loadError}
              </p>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setOverviewToken((value) => value + 1)}
              >
                <Icon name="refresh" className="size-3.5" />
                Try again
              </Button>
            </div>
          ) : nodes.length === 0 ? (
            <div className="flex h-full items-center justify-center">
              <EmptyState
                icon={<Icon name="graph" className="size-5" />}
                title="No files in this view"
                description="Run indexing for this repository or clear the folder/language filters."
              />
            </div>
          ) : (
            <ReactFlow
              nodes={flowNodes}
              edges={flowEdges}
              nodeTypes={nodeTypes}
              onNodeClick={(_, node) => {
                const item = nodes.find((candidate) => String(candidate.id) === node.id);
                if (item) {
                  selectNode(item);
                }
              }}
              onEdgeClick={(_, edge) => {
                const item = edges.find((candidate) => candidate.id === edge.id);
                setSelectedEdge(item ?? null);
                setSelectedNodeId(null);
                setSideTab("details");
              }}
              onPaneClick={() => {
                setSelectedNodeId(null);
                setSelectedEdge(null);
              }}
              minZoom={0.05}
              maxZoom={2}
              nodesConnectable={false}
              proOptions={{ hideAttribution: true }}
              className="[&_.react-flow__attribution]:hidden"
            >
              <Background gap={26} size={1} color="#1b2230" />
            </ReactFlow>
          )}

          {!loading && !loadError && nodes.length > 0 && edges.length === 0 ? (
            <div className="pointer-events-none absolute inset-x-0 top-3 flex justify-center">
              <p className="pointer-events-auto rounded-full border border-line bg-surface/90 px-3 py-1 text-[10px] text-ink-muted">
                No resolved local imports in this view.{" "}
                {overview
                  ? `${overview.statistics.unresolved_imports} unresolved, ${overview.statistics.external_imports} external declarations.`
                  : ""}
              </p>
            </div>
          ) : null}
        </Panel>

        <Panel className="flex h-[72vh] min-h-[500px] flex-col overflow-hidden">
          <div role="tablist" aria-label="Architecture side panel" className="flex gap-1 border-b border-line p-2">
            {(
              [
                ["details", "Details"],
                ["statistics", "Statistics"],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={sideTab === value}
                onClick={() => setSideTab(value)}
                className={cn(
                  "rounded-md px-2.5 py-1.5 text-[11px] font-medium transition-colors",
                  sideTab === value
                    ? "bg-surface-raised text-ink"
                    : "text-ink-faint hover:text-ink",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="min-h-0 flex-1 overflow-auto">
            {sideTab === "details" ? (
              <GraphDetailsPanel
                repoId={repository.id}
                selectedNodeId={selectedNodeId}
                details={details}
                selectedEdge={selectedEdge}
                expanding={expanding}
                onSelectNode={selectNode}
                onExpand={(fileId) => void expandNeighborhood(fileId)}
              />
            ) : (
              <GraphStatsPanel
                statistics={overview?.statistics ?? null}
                limited={limited}
              />
            )}
          </div>
        </Panel>
      </div>
    </div>
  );
}

export function ArchitectureView() {
  return (
    <ReactFlowProvider>
      <ArchitectureWorkspace />
    </ReactFlowProvider>
  );
}
