"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { Icon } from "@/components/ui/icons";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchTree, type TreeEntry } from "@/lib/api/repos";
import { errorMessage } from "@/lib/format";
import { cn } from "@/lib/utils/cn";

function ancestorsOf(path: string): string[] {
  if (!path) {
    return [""];
  }
  const parts = path.split("/").slice(0, -1);
  const result = [""];
  let current = "";
  for (const part of parts) {
    current = current ? `${current}/${part}` : part;
    result.push(current);
  }
  return result;
}

interface FileTreeProps {
  repoId: number;
  activePath: string;
  onSelect: (path: string) => void;
}

export function FileTree({ repoId, activePath, onSelect }: FileTreeProps) {
  const [children, setChildren] = useState<Record<string, TreeEntry[]>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const loaded = useRef<Set<string>>(new Set());

  const loadDir = useCallback(
    async (path: string) => {
      try {
        const data = await fetchTree(repoId, path);
        loaded.current.add(path);
        setChildren((previous) => ({ ...previous, [path]: data.entries }));
        setErrors((previous) => {
          if (!(path in previous)) {
            return previous;
          }
          const next = { ...previous };
          delete next[path];
          return next;
        });
      } catch (caught) {
        setErrors((previous) => ({ ...previous, [path]: errorMessage(caught) }));
      }
    },
    [repoId],
  );

  useEffect(() => {
    void loadDir("");
  }, [loadDir]);

  // Reveal the selected file: load every ancestor, then expand them.
  useEffect(() => {
    if (!activePath) {
      return;
    }
    let cancelled = false;
    const parents = ancestorsOf(activePath);

    (async () => {
      for (const parent of parents) {
        if (!loaded.current.has(parent)) {
          await loadDir(parent);
        }
      }
      if (!cancelled) {
        setExpanded((previous) => new Set([...previous, ...parents]));
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [activePath, loadDir]);

  const toggle = (path: string) => {
    const next = new Set(expanded);
    if (next.has(path)) {
      next.delete(path);
    } else {
      next.add(path);
      if (!loaded.current.has(path)) {
        void loadDir(path);
      }
    }
    setExpanded(next);
  };

  const renderLevel = (path: string, depth: number): ReactNode => {
    const loadError = errors[path];
    if (loadError) {
      return (
        <div role="alert" className="px-2 py-1.5 text-[11px] text-danger">
          {loadError}
          <button
            type="button"
            onClick={() => void loadDir(path)}
            className="ml-2 underline underline-offset-2"
          >
            Retry
          </button>
        </div>
      );
    }

    const entries = children[path];
    if (!entries) {
      return (
        <div className="space-y-1.5 px-2 py-2">
          <Skeleton className="h-3.5 w-40" />
          <Skeleton className="h-3.5 w-32" />
          <Skeleton className="h-3.5 w-36" />
        </div>
      );
    }

    if (entries.length === 0) {
      return <p className="px-2 py-2 text-[11px] text-ink-faint">Empty folder</p>;
    }

    return (
      <ul className="space-y-0.5">
        {entries.map((entry) => {
          if (entry.type === "directory") {
            const isOpen = expanded.has(entry.path);
            return (
              <li key={entry.path}>
                <button
                  type="button"
                  aria-expanded={isOpen}
                  onClick={() => toggle(entry.path)}
                  style={{ paddingLeft: 8 + depth * 12 }}
                  className="flex w-full items-center gap-1.5 rounded-md py-1.5 pr-2 text-left text-xs text-ink-muted transition-colors hover:bg-surface-raised hover:text-ink"
                >
                  <Icon
                    name={isOpen ? "chevron-down" : "chevron-right"}
                    className="size-3 shrink-0 text-ink-faint"
                  />
                  <Icon
                    name={isOpen ? "folder-open" : "folder"}
                    className="size-3.5 shrink-0 text-ink-faint"
                  />
                  <span className="truncate">{entry.name}</span>
                  {typeof entry.child_count === "number" ? (
                    <span className="ml-auto font-mono text-[10px] text-ink-faint">
                      {entry.child_count}
                    </span>
                  ) : null}
                </button>
                {isOpen ? <div>{renderLevel(entry.path, depth + 1)}</div> : null}
              </li>
            );
          }

          const active = entry.path === activePath;
          return (
            <li key={entry.path}>
              <button
                type="button"
                onClick={() => onSelect(entry.path)}
                aria-current={active ? "page" : undefined}
                style={{ paddingLeft: 8 + depth * 12 + 18 }}
                className={cn(
                  "flex w-full items-center gap-1.5 rounded-md py-1.5 pr-2 text-left text-xs transition-colors",
                  active
                    ? "bg-accent/10 text-ink"
                    : "text-ink-muted hover:bg-surface-raised hover:text-ink",
                )}
              >
                <Icon
                  name="file"
                  className={cn("size-3.5 shrink-0", active ? "text-accent" : "text-ink-faint")}
                />
                <span className="truncate">{entry.name}</span>
                {entry.skip_reason === "too_large" ? (
                  <span className="ml-auto text-[9px] uppercase tracking-wide text-warn">large</span>
                ) : null}
              </button>
            </li>
          );
        })}
      </ul>
    );
  };

  return <nav aria-label="Repository files">{renderLevel("", 0)}</nav>;
}
