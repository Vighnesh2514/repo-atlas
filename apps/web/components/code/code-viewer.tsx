"use client";

import { Highlight, themes } from "prism-react-renderer";
import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchFile, type FileContent } from "@/lib/api/repos";
import { errorMessage, formatBytes, formatCount } from "@/lib/format";
import { cn } from "@/lib/utils/cn";

const MAX_HIGHLIGHT_CHARS = 200_000;

function prismLanguage(file: FileContent): string | null {
  if (file.language === "typescript") {
    return file.extension === ".tsx" ? "tsx" : "typescript";
  }
  if (file.language === "tsx") {
    return "tsx";
  }
  if (file.language === "javascript") {
    return file.extension === ".jsx" ? "jsx" : "javascript";
  }
  if (file.language === "python") {
    return "python";
  }

  switch (file.extension) {
    case ".json":
    case ".jsonc":
      return "json";
    case ".css":
    case ".scss":
    case ".less":
      return "css";
    case ".html":
    case ".htm":
    case ".xml":
    case ".svg":
    case ".vue":
    case ".svelte":
      return "markup";
    case ".sh":
    case ".bash":
    case ".zsh":
      return "bash";
    case ".yaml":
    case ".yml":
      return "yaml";
    case ".md":
    case ".mdx":
      return "markdown";
    default:
      return null;
  }
}

const PARSE_BADGE: Record<string, { label: string; className: string }> = {
  ok: { label: "Parsed", className: "border-ok/25 bg-ok/10 text-ok" },
  partial: { label: "Partial parse", className: "border-warn/25 bg-warn/10 text-warn" },
  failed: { label: "Parse failed", className: "border-danger/25 bg-danger/10 text-danger" },
  skipped: { label: "Not parsed", className: "border-line bg-surface-raised text-ink-faint" },
};

interface CodeViewerProps {
  repoId: number;
  path: string;
  focusLine?: number | null;
  focusEndLine?: number | null;
}

type ViewerState =
  | { status: "loading" }
  | { status: "ready"; file: FileContent }
  | { status: "error"; message: string };

export function CodeViewer({ repoId, path, focusLine, focusEndLine }: CodeViewerProps) {
  const [state, setState] = useState<ViewerState>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const bodyRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!path) {
      return;
    }
    let cancelled = false;

    (async () => {
      try {
        const file = await fetchFile(repoId, path);
        if (!cancelled) {
          setState({ status: "ready", file });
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

  useEffect(() => {
    if (!focusLine || state.status !== "ready") {
      return;
    }
    const container = bodyRef.current;
    if (!container) {
      return;
    }
    const target = container.querySelector<HTMLElement>(`[data-line="${focusLine}"]`);
    if (target && typeof target.scrollIntoView === "function") {
      target.scrollIntoView({ block: "center" });
    }
  }, [focusLine, focusEndLine, state]);

  const retry = useCallback(() => {
    setState({ status: "loading" });
    setAttempt((value) => value + 1);
  }, []);

  if (!path) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
        <span className="flex size-11 items-center justify-center rounded-xl border border-line bg-surface-raised text-ink-faint">
          <Icon name="code" className="size-5" />
        </span>
        <div>
          <p className="text-sm font-medium text-ink">No file selected</p>
          <p className="mt-1 text-xs text-ink-faint">
            Choose a file from the tree, or search by name.
          </p>
        </div>
      </div>
    );
  }

  if (state.status === "loading") {
    return (
      <div className="flex h-full flex-col">
        <div className="border-b border-line px-4 py-2.5">
          <Skeleton className="h-3.5 w-56" />
        </div>
        <div className="space-y-2 p-4">
          {[72, 54, 88, 40, 66, 78, 50, 60].map((width, index) => (
            <Skeleton key={index} className="h-3.5" style={{ width: `${width}%` }} />
          ))}
        </div>
      </div>
    );
  }

  if (state.status === "error") {
    return (
      <div className="flex h-full flex-col">
        <div className="border-b border-line px-4 py-2.5">
          <p className="truncate font-mono text-[11px] text-ink-muted">{path}</p>
        </div>
        <div className="flex flex-1 flex-col items-center justify-center gap-3 p-8 text-center">
          <span className="flex size-10 items-center justify-center rounded-lg border border-danger/30 bg-danger/10 text-danger">
            <Icon name="alert" className="size-4" />
          </span>
          <p role="alert" className="max-w-md text-sm text-danger">
            {state.message}
          </p>
          <Button variant="secondary" size="sm" onClick={retry}>
            <Icon name="refresh" className="size-3.5" />
            Retry
          </Button>
        </div>
      </div>
    );
  }

  const file = state.file;
  const normalized = file.content.replace(/\r\n?/g, "\n");
  const tooLargeToHighlight = normalized.length > MAX_HIGHLIGHT_CHARS;
  const language = tooLargeToHighlight ? null : prismLanguage(file);
  const lineCount = normalized === "" ? 0 : normalized.split("\n").length;
  const badge = PARSE_BADGE[file.parse_status] ?? {
    label: file.parse_status,
    className: "border-line bg-surface-raised text-ink-faint",
  };

  const isFocused = (line: number) =>
    focusLine != null && line >= focusLine && line <= (focusEndLine ?? focusLine);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-line px-4 py-2.5">
        <Icon name="file" className="size-3.5 shrink-0 text-ink-faint" />
        <span className="min-w-0 truncate font-mono text-[11px] text-ink" title={file.path}>
          {file.path}
        </span>
        <div className="ml-auto flex flex-wrap items-center gap-2 text-[10px] text-ink-faint">
          <span className="rounded border border-line px-1.5 py-0.5 uppercase tracking-wide">
            {file.language ?? file.extension.replace(".", "") ?? "text"}
          </span>
          <span
            className={cn("rounded border px-1.5 py-0.5 uppercase tracking-wide", badge.className)}
            title={file.parse_error ?? undefined}
          >
            {badge.label}
          </span>
          <span>{formatBytes(file.size_bytes)}</span>
          <span>{formatCount(lineCount)} lines</span>
          {file.language ? <span>{formatCount(file.symbol_count)} symbols</span> : null}
          <span className="hidden sm:inline">Read-only</span>
        </div>
      </div>

      {!file.language ? (
        <p className="border-b border-line bg-canvas/40 px-4 py-1.5 text-[11px] text-ink-faint">
          This file type is not parsed into symbols or dependencies. Its text is shown read-only.
        </p>
      ) : null}

      {tooLargeToHighlight ? (
        <p className="border-b border-line bg-warn/5 px-4 py-1.5 text-[11px] text-warn">
          Large file — syntax highlighting disabled for performance.
        </p>
      ) : null}

      <div ref={bodyRef} className="min-h-0 flex-1 overflow-auto bg-canvas/40">
        {language ? (
          <Highlight theme={themes.vsDark} code={normalized} language={language}>
            {({ tokens, getLineProps, getTokenProps }) => (
              <pre className="min-w-full font-mono text-[12.5px] leading-6">
                {tokens.map((line, index) => {
                  const lineProps = getLineProps({ line });
                  const lineNumber = index + 1;
                  return (
                    <div
                      key={index}
                      {...lineProps}
                      data-line={lineNumber}
                      className={cn(
                        "flex",
                        lineProps.className,
                        isFocused(lineNumber) && "bg-accent/10",
                      )}
                    >
                      <span className="sticky left-0 w-12 shrink-0 select-none border-r border-line/70 bg-surface pr-3 text-right text-[11px] text-ink-faint">
                        {lineNumber}
                      </span>
                      <span className="whitespace-pre px-4">
                        {line.map((token, key) => (
                          <span key={key} {...getTokenProps({ token })} />
                        ))}
                      </span>
                    </div>
                  );
                })}
              </pre>
            )}
          </Highlight>
        ) : (
          <pre className="min-w-full font-mono text-[12.5px] leading-6">
            {normalized.split("\n").map((text, index) => {
              const lineNumber = index + 1;
              return (
                <div
                  key={index}
                  data-line={lineNumber}
                  className={cn("flex", isFocused(lineNumber) && "bg-accent/10")}
                >
                  <span className="sticky left-0 w-12 shrink-0 select-none border-r border-line/70 bg-surface pr-3 text-right text-[11px] text-ink-faint">
                    {lineNumber}
                  </span>
                  <span className="whitespace-pre px-4 text-ink-muted">{text || " "}</span>
                </div>
              );
            })}
          </pre>
        )}
      </div>
    </div>
  );
}
