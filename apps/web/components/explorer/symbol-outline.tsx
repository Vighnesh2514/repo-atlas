"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Icon } from "@/components/ui/icons";
import { Skeleton } from "@/components/ui/skeleton";
import {
  listSymbols,
  type FileParseMeta,
  type SymbolItem,
  type SymbolList,
} from "@/lib/api/intelligence";
import { errorMessage, formatCount } from "@/lib/format";
import { cn } from "@/lib/utils/cn";

type OutlineState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "ready"; data: SymbolList }
  | { status: "error"; message: string };

interface SymbolNode {
  symbol: SymbolItem;
  children: SymbolNode[];
}

function buildTree(symbols: SymbolItem[]): SymbolNode[] {
  const nodes = new Map<number, SymbolNode>();
  for (const symbol of symbols) {
    nodes.set(symbol.id, { symbol, children: [] });
  }

  const roots: SymbolNode[] = [];
  for (const symbol of symbols) {
    const node = nodes.get(symbol.id);
    if (!node) {
      continue;
    }
    const parent = symbol.parent_id !== null ? nodes.get(symbol.parent_id) : undefined;
    if (parent) {
      parent.children.push(node);
    } else {
      roots.push(node);
    }
  }
  return roots;
}

const KIND_ABBREVIATION: Record<string, string> = {
  class: "class",
  function: "fn",
  method: "method",
  interface: "iface",
  type_alias: "type",
  enum: "enum",
  variable: "var",
  module: "module",
  decorator: "decor",
};

function parseTone(status: string): string {
  switch (status) {
    case "ok":
      return "border-ok/25 bg-ok/10 text-ok";
    case "partial":
      return "border-warn/25 bg-warn/10 text-warn";
    case "failed":
      return "border-danger/25 bg-danger/10 text-danger";
    default:
      return "border-line bg-surface-raised text-ink-faint";
  }
}

function parseLabel(status: string): string {
  switch (status) {
    case "ok":
      return "Parsed";
    case "partial":
      return "Partial parse";
    case "failed":
      return "Parse failed";
    case "skipped":
      return "Not parsed";
    default:
      return status;
  }
}

interface SymbolOutlineProps {
  repoId: number;
  path: string;
  onSelect: (symbol: { file_path: string; start_line: number; end_line: number }) => void;
}

export function SymbolOutline({ repoId, path, onSelect }: SymbolOutlineProps) {
  const [state, setState] = useState<OutlineState>(
    path ? { status: "loading" } : { status: "idle" },
  );
  const [attempt, setAttempt] = useState(0);
  const [collapsed, setCollapsed] = useState<Set<number>>(new Set());

  const [query, setQuery] = useState("");
  const [searchState, setSearchState] = useState<"idle" | "loading" | "done" | "error">("idle");
  const [results, setResults] = useState<SymbolItem[]>([]);
  const [searchError, setSearchError] = useState<string | null>(null);
  const searchId = useRef(0);

  useEffect(() => {
    if (!path) {
      return;
    }
    let cancelled = false;

    (async () => {
      try {
        const data = await listSymbols(repoId, { path, limit: 500 });
        if (!cancelled) {
          setState({ status: "ready", data });
        }
      } catch (caught) {
        if (!cancelled) {
          setState({ status: "error", message: errorMessage(caught) });
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [repoId, path, attempt]);

  const runSearch = useCallback(
    async (value: string) => {
      const id = searchId.current + 1;
      searchId.current = id;
      try {
        const data = await listSymbols(repoId, { q: value, limit: 30 });
        if (searchId.current !== id) {
          return;
        }
        setResults(data.symbols);
        setSearchError(null);
        setSearchState("done");
      } catch (caught) {
        if (searchId.current !== id) {
          return;
        }
        setSearchError(errorMessage(caught));
        setSearchState("error");
      }
    },
    [repoId],
  );

  useEffect(() => {
    const value = query.trim();
    if (value.length < 2) {
      return;
    }
    const timer = setTimeout(() => {
      void runSearch(value);
    }, 250);
    return () => clearTimeout(timer);
  }, [query, runSearch]);

  const onQueryChange = (value: string) => {
    setQuery(value);
    if (value.trim().length < 2) {
      setResults([]);
      setSearchError(null);
      setSearchState("idle");
      return;
    }
    setSearchState("loading");
  };

  const tree = useMemo(
    () => (state.status === "ready" ? buildTree(state.data.symbols) : []),
    [state],
  );

  const fileMeta: FileParseMeta | null = state.status === "ready" ? state.data.file : null;
  const searching = query.trim().length >= 2;

  const toggle = (id: number) => {
    setCollapsed((previous) => {
      const next = new Set(previous);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const renderNode = (node: SymbolNode, depth: number) => {
    const symbol = node.symbol;
    const isCollapsed = collapsed.has(symbol.id);
    const visibility = symbol.visibility && symbol.visibility !== "public" ? symbol.visibility : null;

    return (
      <li key={symbol.id}>
        <div
          className="group flex items-center gap-1 rounded-md pr-2 text-xs hover:bg-surface-raised"
          style={{ paddingLeft: 4 + depth * 12 }}
        >
          {node.children.length > 0 ? (
            <button
              type="button"
              onClick={() => toggle(symbol.id)}
              aria-label={isCollapsed ? `Expand ${symbol.name}` : `Collapse ${symbol.name}`}
              className="flex size-4 shrink-0 items-center justify-center text-ink-faint hover:text-ink"
            >
              <Icon name={isCollapsed ? "chevron-right" : "chevron-down"} className="size-3" />
            </button>
          ) : (
            <span className="size-4 shrink-0" />
          )}

          <button
            type="button"
            onClick={() =>
              onSelect({
                file_path: symbol.file_path,
                start_line: symbol.start_line,
                end_line: symbol.end_line,
              })
            }
            className="flex min-w-0 flex-1 items-center gap-1.5 py-1 text-left"
          >
            <span className="shrink-0 rounded border border-line px-1 py-0.5 font-mono text-[9px] uppercase text-ink-faint">
              {KIND_ABBREVIATION[symbol.kind] ?? symbol.kind}
            </span>
            <span className="truncate text-ink-muted group-hover:text-ink">{symbol.name}</span>
            {symbol.is_exported ? (
              <span
                aria-label="exported"
                title="Exported"
                className="size-1 shrink-0 rounded-full bg-accent"
              />
            ) : null}
            {visibility ? (
              <span className="shrink-0 text-[9px] text-ink-faint">{visibility}</span>
            ) : null}
            <span className="ml-auto shrink-0 font-mono text-[10px] text-ink-faint">
              {symbol.start_line}
            </span>
          </button>
        </div>

        {node.children.length > 0 && !isCollapsed ? (
          <ul>{node.children.map((child) => renderNode(child, depth + 1))}</ul>
        ) : null}
      </li>
    );
  };

  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-line p-2.5">
        <div className="relative">
          <Icon
            name="search"
            className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-faint"
          />
          <input
            value={query}
            onChange={(event) => onQueryChange(event.target.value)}
            placeholder="Search symbols…"
            aria-label="Search repository symbols"
            spellCheck={false}
            autoComplete="off"
            className="h-8 w-full rounded-lg border border-line bg-canvas pl-8 pr-8 text-[12px] text-ink placeholder:text-ink-faint focus:border-accent/60 focus:outline-none"
          />
          {query ? (
            <button
              type="button"
              onClick={() => onQueryChange("")}
              aria-label="Clear symbol search"
              className="absolute right-1.5 top-1/2 flex size-5 -translate-y-1/2 items-center justify-center rounded text-ink-faint hover:text-ink"
            >
              <Icon name="close" className="size-3" />
            </button>
          ) : null}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-auto p-1.5">
        {searching ? (
          <div>
            {searchState === "loading" ? (
              <p className="px-2 py-2 text-[11px] text-ink-faint">Searching…</p>
            ) : null}
            {searchState === "error" ? (
              <p role="alert" className="px-2 py-2 text-[11px] text-danger">
                {searchError}
              </p>
            ) : null}
            {searchState === "done" && results.length === 0 ? (
              <p className="px-2 py-2 text-[11px] text-ink-faint">
                No symbols match “{query.trim()}”.
              </p>
            ) : null}
            {searchState === "done" && results.length > 0 ? (
              <ul className="space-y-0.5" aria-label="Symbol search results">
                {results.map((symbol) => (
                  <li key={symbol.id}>
                    <button
                      type="button"
                      onClick={() =>
                        onSelect({
                          file_path: symbol.file_path,
                          start_line: symbol.start_line,
                          end_line: symbol.end_line,
                        })
                      }
                      className="w-full rounded-md px-2 py-1.5 text-left transition-colors hover:bg-surface-raised"
                    >
                      <span className="flex items-center gap-1.5">
                        <span className="rounded border border-line px-1 py-0.5 font-mono text-[9px] uppercase text-ink-faint">
                          {KIND_ABBREVIATION[symbol.kind] ?? symbol.kind}
                        </span>
                        <span className="truncate text-[11px] text-ink">{symbol.name}</span>
                      </span>
                      <span className="mt-0.5 block truncate font-mono text-[10px] text-ink-faint">
                        {symbol.file_path}:{symbol.start_line}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : (
          <>
            {!path ? (
              <p className="px-2 py-3 text-[11px] leading-relaxed text-ink-faint">
                Select a file to see its symbols, or search the whole repository.
              </p>
            ) : null}

            {path && state.status === "loading" ? (
              <div className="space-y-1.5 p-1">
                <Skeleton className="h-4 w-40" />
                <Skeleton className="h-4 w-32" />
                <Skeleton className="h-4 w-44" />
                <Skeleton className="h-4 w-28" />
              </div>
            ) : null}

            {path && state.status === "error" ? (
              <div role="alert" className="p-2 text-[11px] text-danger">
                {state.message}
                <button
                  type="button"
                  onClick={() => {
                    setState({ status: "loading" });
                    setAttempt((value) => value + 1);
                  }}
                  className="ml-2 underline underline-offset-2"
                >
                  Retry
                </button>
              </div>
            ) : null}

            {fileMeta ? (
              <div className="mb-1.5 flex flex-wrap items-center gap-1.5 px-1.5 pt-1">
                <span
                  className={cn(
                    "rounded-full border px-2 py-0.5 text-[10px]",
                    parseTone(fileMeta.parse_status),
                  )}
                  title={fileMeta.parse_error ?? undefined}
                >
                  {parseLabel(fileMeta.parse_status)}
                </span>
                <span className="text-[10px] text-ink-faint">
                  {formatCount(fileMeta.symbol_count)} symbols
                </span>
              </div>
            ) : null}

            {state.status === "ready" && tree.length > 0 ? (
              <ul aria-label="File symbols">{tree.map((node) => renderNode(node, 0))}</ul>
            ) : null}

            {state.status === "ready" && tree.length === 0 ? (
              <p className="px-2 py-3 text-[11px] text-ink-faint">
                No symbols extracted from this file.
              </p>
            ) : null}
          </>
        )}
      </div>
    </div>
  );
}
