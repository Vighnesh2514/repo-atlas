"use client";

import { useCallback, useEffect, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import { Skeleton } from "@/components/ui/skeleton";
import { listDirectories, listRoots, type DirectoryListing, type RootsResponse } from "@/lib/api/repos";
import { errorMessage } from "@/lib/format";

type PickerState =
  | { status: "loading" }
  | { status: "ready"; listing: DirectoryListing }
  | { status: "error"; message: string };

interface DirectoryPickerProps {
  onClose: () => void;
  onSelect: (path: string) => void;
}

/**
 * Server-side directory browser. The browser cannot hand us a real filesystem
 * path, so the backend lists folder names only (never file contents).
 */
export function DirectoryPicker({ onClose, onSelect }: DirectoryPickerProps) {
  const titleId = useId();
  const [roots, setRoots] = useState<RootsResponse | null>(null);
  const [state, setState] = useState<PickerState>({ status: "loading" });

  const load = useCallback(async (path: string) => {
    try {
      const listing = await listDirectories(path);
      setState({ status: "ready", listing });
    } catch (caught) {
      setState({ status: "error", message: errorMessage(caught) });
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const rootData = await listRoots();
        if (cancelled) {
          return;
        }
        setRoots(rootData);
        const start = rootData.home ?? rootData.roots[0]?.path;
        if (!start) {
          setState({ status: "error", message: "No local directories were found." });
          return;
        }
        const listing = await listDirectories(start);
        if (!cancelled) {
          setState({ status: "ready", listing });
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
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const navigate = (path: string) => {
    setState({ status: "loading" });
    void load(path);
  };

  const currentPath = state.status === "ready" ? state.listing.path : null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <button
        type="button"
        aria-label="Close folder picker"
        onClick={onClose}
        className="absolute inset-0 bg-black/65 backdrop-blur-[2px]"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="relative z-10 flex max-h-[80vh] w-full max-w-2xl flex-col overflow-hidden rounded-panel border border-line bg-surface shadow-2xl shadow-black/50"
      >
        <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
          <div>
            <h2 id={titleId} className="text-sm font-medium text-ink">
              Choose a folder
            </h2>
            <p className="mt-0.5 text-[11px] text-ink-faint">
              Local drives only. Links and credential folders are hidden.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="flex size-8 items-center justify-center rounded-lg border border-line text-ink-muted transition-colors hover:bg-surface-raised hover:text-ink"
          >
            <Icon name="close" className="size-4" />
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 border-b border-line px-4 py-2.5">
          {roots?.roots.map((root) => (
            <button
              key={root.path}
              type="button"
              onClick={() => navigate(root.path)}
              className="rounded-md border border-line bg-surface-raised px-2 py-1 font-mono text-[11px] text-ink-muted transition-colors hover:text-ink"
            >
              {root.label}
            </button>
          ))}
          {roots?.home ? (
            <button
              type="button"
              onClick={() => roots.home && navigate(roots.home)}
              className="rounded-md border border-line bg-surface-raised px-2 py-1 text-[11px] text-ink-muted transition-colors hover:text-ink"
            >
              Home
            </button>
          ) : null}
        </div>

        <div className="flex items-center gap-2 border-b border-line px-4 py-3">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              if (state.status === "ready" && state.listing.parent) {
                navigate(state.listing.parent);
              }
            }}
            disabled={state.status !== "ready" || !state.listing.parent}
            aria-label="Go to parent folder"
          >
            <Icon name="arrow-left" className="size-3.5" />
            Up
          </Button>
          <p
            className="min-w-0 flex-1 truncate font-mono text-[11px] text-ink-muted"
            title={currentPath ?? undefined}
          >
            {currentPath ?? "…"}
          </p>
        </div>

        <div className="min-h-[220px] flex-1 overflow-y-auto p-2">
          {state.status === "loading" ? (
            <div className="space-y-2 p-2">
              <Skeleton className="h-8 w-2/3" />
              <Skeleton className="h-8 w-1/2" />
              <Skeleton className="h-8 w-3/5" />
            </div>
          ) : null}

          {state.status === "error" ? (
            <div role="alert" className="p-3 text-xs text-danger">
              {state.message}
            </div>
          ) : null}

          {state.status === "ready" ? (
            state.listing.directories.length === 0 ? (
              <p className="p-3 text-xs text-ink-faint">No subfolders here.</p>
            ) : (
              <ul className="space-y-0.5">
                {state.listing.directories.map((entry) => (
                  <li key={entry.path}>
                    <button
                      type="button"
                      onClick={() => navigate(entry.path)}
                      className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs text-ink-muted transition-colors hover:bg-surface-raised hover:text-ink"
                    >
                      <Icon name="folder" className="size-4 shrink-0 text-ink-faint" />
                      <span className="truncate">{entry.name}</span>
                      <Icon name="chevron-right" className="ml-auto size-3.5 shrink-0 text-ink-faint" />
                    </button>
                  </li>
                ))}
              </ul>
            )
          ) : null}

          {state.status === "ready" && state.listing.truncated ? (
            <p className="px-3 pt-2 text-[11px] text-warn">
              Listing truncated. Open a subfolder to narrow it down.
            </p>
          ) : null}
        </div>

        <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-3">
          <p className="text-[11px] text-ink-faint">
            RepoAtlas only scans the folder you register.
          </p>
          <Button
            onClick={() => {
              if (currentPath) {
                onSelect(currentPath);
                onClose();
              }
            }}
            disabled={!currentPath}
          >
            Use this folder
          </Button>
        </div>
      </div>
    </div>
  );
}
