"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Icon } from "@/components/ui/icons";
import { searchFiles, type SearchResult } from "@/lib/api/repos";
import { errorMessage, formatBytes } from "@/lib/format";

interface FileSearchProps {
  repoId: number;
  onSelect: (path: string) => void;
}

type SearchState = "idle" | "loading" | "done" | "error";

export function FileSearch({ repoId, onSelect }: FileSearchProps) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [state, setState] = useState<SearchState>("idle");
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(0);

  const run = useCallback(
    async (value: string) => {
      const id = requestId.current + 1;
      requestId.current = id;
      try {
        const data = await searchFiles(repoId, value);
        if (requestId.current !== id) {
          return;
        }
        setResults(data);
        setError(null);
        setState("done");
      } catch (caught) {
        if (requestId.current !== id) {
          return;
        }
        setError(errorMessage(caught));
        setState("error");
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
      void run(value);
    }, 250);
    return () => clearTimeout(timer);
  }, [query, run]);

  const onChange = (value: string) => {
    setQuery(value);
    if (value.trim().length < 2) {
      setResults([]);
      setError(null);
      setState("idle");
      return;
    }
    setState("loading");
  };

  return (
    <div>
      <div className="relative">
        <Icon
          name="search"
          className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-faint"
        />
        <input
          value={query}
          onChange={(event) => onChange(event.target.value)}
          placeholder="Search files…"
          aria-label="Search repository files"
          spellCheck={false}
          autoComplete="off"
          className="h-8 w-full rounded-lg border border-line bg-canvas pl-8 pr-8 text-[12px] text-ink placeholder:text-ink-faint focus:border-accent/60 focus:outline-none"
        />
        {query ? (
          <button
            type="button"
            onClick={() => onChange("")}
            aria-label="Clear search"
            className="absolute right-1.5 top-1/2 flex size-5 -translate-y-1/2 items-center justify-center rounded text-ink-faint hover:text-ink"
          >
            <Icon name="close" className="size-3" />
          </button>
        ) : null}
      </div>

      {state === "loading" ? (
        <p className="px-1 pt-2 text-[11px] text-ink-faint">Searching…</p>
      ) : null}

      {state === "error" ? (
        <p role="alert" className="px-1 pt-2 text-[11px] text-danger">
          {error}
        </p>
      ) : null}

      {state === "done" ? (
        results.length === 0 ? (
          <p className="px-1 pt-2 text-[11px] text-ink-faint">No files match “{query.trim()}”.</p>
        ) : (
          <ul className="mt-2 max-h-56 space-y-0.5 overflow-y-auto" aria-label="Search results">
            {results.map((result) => (
              <li key={result.path}>
                <button
                  type="button"
                  onClick={() => onSelect(result.path)}
                  className="w-full rounded-md px-2 py-1.5 text-left transition-colors hover:bg-surface-raised"
                >
                  <span className="block truncate text-[11px] text-ink">{result.name}</span>
                  <span className="block truncate font-mono text-[10px] text-ink-faint">
                    {result.path} · {formatBytes(result.size_bytes)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  );
}
