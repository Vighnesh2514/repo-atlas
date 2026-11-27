"use client";

import { Highlight, themes } from "prism-react-renderer";
import Link from "next/link";
import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Icon } from "@/components/ui/icons";
import type { AICitation, AIAskResult } from "@/lib/api/ai";
import { cn } from "@/lib/utils/cn";

const CONFIDENCE_TONE = {
  high: "ok",
  medium: "accent",
  low: "warn",
  insufficient: "neutral",
} as const;

function CodeBlock({ code, language }: { code: string; language: string }) {
  if (!language || language === "text" || code.length > 20_000) {
    return (
      <pre className="overflow-x-auto rounded-lg border border-line bg-canvas/80 p-3 font-mono text-[12px] leading-6 text-ink-muted">
        {code}
      </pre>
    );
  }
  return (
    <Highlight theme={themes.vsDark} code={code.replace(/\n$/, "")} language={language}>
      {({ tokens, getLineProps, getTokenProps }) => (
        <pre className="overflow-x-auto rounded-lg border border-line bg-canvas/80 p-3 font-mono text-[12px] leading-6">
          {tokens.map((line, lineIndex) => (
            <div key={lineIndex} {...getLineProps({ line })}>
              {line.map((token, tokenIndex) => (
                <span key={tokenIndex} {...getTokenProps({ token })} />
              ))}
            </div>
          ))}
        </pre>
      )}
    </Highlight>
  );
}

function inline(text: string, keyPrefix: string): ReactNode[] {
  // Keep this deliberately small: the backend returns plain Markdown, and raw
  // HTML is never injected. Only inline code and bold spans are interpreted.
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
  return parts.filter(Boolean).map((part, index) => {
    const key = `${keyPrefix}-${index}`;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code key={key} className="rounded bg-surface-raised px-1 py-0.5 font-mono text-[0.92em] text-ink">
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={key} className="font-semibold text-ink">
          {part.slice(2, -2)}
        </strong>
      );
    }
    return <span key={key}>{part}</span>;
  });
}

export function MarkdownBlock({ text }: { text: string }) {
  const lines = text.split(/\r?\n/);
  const blocks: ReactNode[] = [];
  let index = 0;
  let paragraph: string[] = [];

  const flush = () => {
    if (paragraph.length) {
      const content = paragraph.join(" ");
      blocks.push(
        <p key={`p-${blocks.length}`} className="text-[13px] leading-6 text-ink-muted">
          {inline(content, `p-${blocks.length}`)}
        </p>,
      );
      paragraph = [];
    }
  };

  while (index < lines.length) {
    const line = lines[index];
    if (line.startsWith("```")) {
      flush();
      const language = line.slice(3).trim();
      const code: string[] = [];
      index += 1;
      while (index < lines.length && !lines[index].startsWith("```")) {
        code.push(lines[index]);
        index += 1;
      }
      index += 1;
      blocks.push(
        <CodeBlock key={`code-${blocks.length}`} code={code.join("\n")} language={language} />,
      );
      continue;
    }
    if (/^#{1,3}\s/.test(line)) {
      flush();
      const level = line.match(/^#+/)?.[0].length ?? 1;
      const content = line.replace(/^#{1,3}\s+/, "");
      const className =
        level === 1
          ? "text-base font-semibold text-ink"
          : level === 2
            ? "text-sm font-semibold text-ink"
            : "text-[13px] font-semibold text-ink";
      blocks.push(
        <p key={`h-${blocks.length}`} className={className}>
          {inline(content, `h-${blocks.length}`)}
        </p>,
      );
      index += 1;
      continue;
    }
    if (/^\s*[-*]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
      flush();
      const items: string[] = [];
      while (
        index < lines.length &&
        (/^\s*[-*]\s+/.test(lines[index]) || /^\s*\d+[.)]\s+/.test(lines[index]))
      ) {
        items.push(lines[index].replace(/^\s*(?:[-*]|\d+[.)])\s+/, ""));
        index += 1;
      }
      blocks.push(
        <ul key={`ul-${blocks.length}`} className="list-disc space-y-1 pl-5 text-[13px] leading-6 text-ink-muted">
          {items.map((item, itemIndex) => (
            <li key={itemIndex}>{inline(item, `li-${blocks.length}-${itemIndex}`)}</li>
          ))}
        </ul>,
      );
      continue;
    }
    if (!line.trim()) {
      flush();
      index += 1;
      continue;
    }
    paragraph.push(line.trim());
    index += 1;
  }
  flush();
  return <div className="space-y-3">{blocks}</div>;
}

export function CitationLink({
  repoId,
  citation,
}: {
  repoId: number;
  citation: AICitation;
}) {
  const params = new URLSearchParams({
    repo: String(repoId),
    path: citation.path,
    line: String(citation.start_line),
    endLine: String(citation.end_line),
  });
  return (
    <Link
      href={`/explorer?${params.toString()}`}
      target="_blank"
      rel="noreferrer"
      className="inline-flex max-w-full items-center gap-1 rounded border border-line bg-surface-raised px-1.5 py-0.5 font-mono text-[10px] text-ink-muted transition-colors hover:border-accent/40 hover:text-ink"
      title={`${citation.path}:${citation.start_line}-${citation.end_line}`}
    >
      <Icon name="code" className="size-3 shrink-0" />
      <span className="truncate">
        {citation.symbol || citation.path}:{citation.start_line}-{citation.end_line}
      </span>
    </Link>
  );
}

export function AnswerCard({ result, repoId }: { result: AIAskResult; repoId: number }) {
  const insufficient = result.status === "insufficient_evidence";
  return (
    <article className="rounded-panel border border-line bg-surface p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={CONFIDENCE_TONE[result.answer.confidence.label]}>
          {result.answer.confidence.label === "insufficient"
            ? "Insufficient evidence"
            : `${result.answer.confidence.label} confidence`}
        </Badge>
        <span className="text-[10px] text-ink-faint">{result.intent.name.replaceAll("_", " ")}</span>
        {result.provider ? (
          <span className="ml-auto font-mono text-[10px] text-ink-faint">
            {result.provider.name}/{result.provider.model}
          </span>
        ) : null}
      </div>

      {insufficient ? (
        <div className="mt-3 flex gap-2 rounded-lg border border-warn/25 bg-warn/10 p-3 text-[12px] leading-5 text-warn">
          <Icon name="alert" className="mt-0.5 size-3.5 shrink-0" />
          <span>{result.answer.direct_answer}</span>
        </div>
      ) : (
        <div className="mt-3 space-y-3">
          <MarkdownBlock text={result.answer.direct_answer} />
          {result.answer.explanation ? <MarkdownBlock text={result.answer.explanation} /> : null}
        </div>
      )}

      {result.answer.claims.length > 0 ? (
        <div className="mt-4 space-y-2">
          <p className="text-[10px] font-medium uppercase tracking-[0.12em] text-ink-faint">Claims</p>
          {result.answer.claims.map((claim, index) => (
            <div key={`${index}-${claim.text.slice(0, 24)}`} className="rounded-lg border border-line bg-canvas/40 p-2.5">
              <div className="flex items-start gap-2">
                <Badge tone={claim.support === "supported" ? "ok" : "warn"}>
                  {claim.support === "supported" ? "Supported" : "Inferred"}
                </Badge>
                <p className="min-w-0 flex-1 text-[12px] leading-5 text-ink-muted">{claim.text}</p>
              </div>
              {claim.citations.length > 0 ? (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {claim.citations.map((citation) => (
                    <CitationLink key={`${citation.evidence_id}-${index}`} repoId={repoId} citation={citation} />
                  ))}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}

      <p className="mt-3 text-[10px] leading-4 text-ink-faint">
        {result.answer.confidence.reason}
        {result.answer.missing_evidence ? ` ${result.answer.missing_evidence}` : ""}
      </p>

      {result.warnings.length > 0 || result.limitations.length > 0 ? (
        <details className="mt-3 rounded-lg border border-line bg-canvas/40 p-2.5">
          <summary className="cursor-pointer text-[11px] text-ink-muted">Warnings and limitations</summary>
          <ul className="mt-2 list-disc space-y-1 pl-4 text-[10px] leading-4 text-ink-faint">
            {[...result.warnings, ...result.limitations].map((item, index) => (
              <li key={`${index}-${item.slice(0, 20)}`}>{item}</li>
            ))}
          </ul>
        </details>
      ) : null}

      {result.usage ? (
        <p className="mt-2 font-mono text-[9px] text-ink-faint">
          usage: {result.usage.prompt_tokens} prompt + {result.usage.completion_tokens} completion
          {result.usage.estimated ? " (estimated)" : ""}
        </p>
      ) : null}
    </article>
  );
}

export function AnswerSkeleton() {
  return (
    <div className={cn("rounded-panel border border-line bg-surface p-4")}>
      <div className="h-3 w-24 animate-pulse rounded bg-surface-raised" />
      <div className="mt-3 h-3 w-full animate-pulse rounded bg-surface-raised" />
      <div className="mt-2 h-3 w-4/5 animate-pulse rounded bg-surface-raised" />
      <div className="mt-4 h-16 w-full animate-pulse rounded bg-surface-raised" />
    </div>
  );
}
