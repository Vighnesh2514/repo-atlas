"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { AnswerCard, AnswerSkeleton } from "@/components/assistant/answer-card";
import { PreviewDialog } from "@/components/assistant/preview-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import {
  askAI,
  friendlyAIError,
  getAIStatus,
  grantAIConsent,
  previewAIRequest,
  revokeAIConsent,
  type AIAskResult,
  type AIPreview,
  type AIStatus,
  type HistoryTurn,
} from "@/lib/api/ai";
import { ApiError } from "@/lib/api/client";
import { errorMessage, formatCount } from "@/lib/format";
import { useRepositories } from "@/lib/hooks/use-repositories";
import { cn } from "@/lib/utils/cn";

type AssistantMessage = {
  id: number;
  role: "user" | "assistant";
  content: string;
  result?: AIAskResult;
};

const SUGGESTIONS = [
  "Explain how authentication works in this repository.",
  "Where is the database connection created, and which services use it?",
  "Explain the request lifecycle from the API endpoint to the database.",
  "Which files are responsible for repository scanning?",
];

function historyFromMessages(messages: AssistantMessage[]): HistoryTurn[] {
  const selected: HistoryTurn[] = [];
  let total = 0;
  for (const message of [...messages].reverse()) {
    if (selected.length >= 6) {
      break;
    }
    const raw =
      message.role === "assistant"
        ? message.result?.answer.direct_answer ?? message.content
        : message.content;
    const content = raw.slice(0, 2_000);
    if (total + content.length > 8_000) {
      break;
    }
    selected.unshift({ role: message.role, content });
    total += content.length;
  }
  return selected;
}

function statusBanner(status: AIStatus | null): { tone: string; text: string } | null {
  if (!status) {
    return null;
  }
  if (!status.enabled) {
    return {
      tone: "border-line bg-surface-raised text-ink-muted",
      text: "AI is disabled. Configure REPO_ATLAS_AI_* in apps/api/.env and restart the API.",
    };
  }
  if (!status.configured) {
    return {
      tone: "border-danger/25 bg-danger/10 text-danger",
      text: `AI provider configuration is incomplete${status.config_error ? ` (${status.config_error})` : ""}.`,
    };
  }
  if (!status.consent_current) {
    return {
      tone: "border-warn/25 bg-warn/10 text-warn",
      text: "Review the source context and grant consent before the first send.",
    };
  }
  return {
    tone: "border-ok/25 bg-ok/10 text-ok",
    text: "Consent is current for this provider configuration.",
  };
}

export function AssistantView() {
  const { repositories, loading: reposLoading, error: reposError, refresh } = useRepositories();
  const [requestedRepo, setRequestedRepo] = useState<number | null>(null);
  const repository =
    repositories.find((item) => item.id === requestedRepo) ?? repositories[0];
  const repoId = repository?.id ?? null;

  const [status, setStatus] = useState<AIStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [statusToken, setStatusToken] = useState(0);

  const [messages, setMessages] = useState<AssistantMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [previewLoading, setPreviewLoading] = useState(false);
  const [asking, setAsking] = useState(false);
  const [pending, setPending] = useState<{
    question: string;
    history: HistoryTurn[];
    preview: AIPreview;
  } | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const nextId = useRef(1);
  const messagesEnd = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (repoId === null) {
      return;
    }
    let cancelled = false;
    getAIStatus(repoId).then(
      (value) => {
        if (!cancelled) {
          setStatus(value);
          setStatusError(null);
        }
      },
      (caught: unknown) => {
        if (!cancelled) {
          setStatusError(errorMessage(caught));
          setStatus(null);
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [repoId, statusToken]);

  useEffect(() => {
    messagesEnd.current?.scrollIntoView?.({ block: "end" });
  }, [messages, asking, previewLoading]);

  const selectRepository = (value: string) => {
    setRequestedRepo(Number(value));
    setMessages([]);
    setDraft("");
    setActionError(null);
    setPending(null);
    setStatus(null);
    setStatusError(null);
  };

  const submitQuestion = async (event?: FormEvent) => {
    event?.preventDefault();
    const question = draft.trim();
    if (!question || repoId === null || previewLoading || asking) {
      return;
    }
    if (!status) {
      setActionError("AI status is still loading. Try again in a moment.");
      return;
    }
    setActionError(null);
    setPreviewLoading(true);
    try {
      const preview = await previewAIRequest(repoId, question, historyFromMessages(messages));
      setPending({
        question,
        history: historyFromMessages(messages),
        preview,
      });
    } catch (caught) {
      setActionError(
        caught instanceof ApiError
          ? friendlyAIError(caught.code, caught.message)
          : errorMessage(caught),
      );
    } finally {
      setPreviewLoading(false);
    }
  };

  const confirmSend = async () => {
    if (!pending || !repoId || asking) {
      return;
    }
    setAsking(true);
    setActionError(null);
    try {
      if (!pending.preview.consent.current) {
        const updated = await grantAIConsent(repoId, pending.preview.consent.config_fingerprint);
        setStatus(updated);
      }
      const result = await askAI(
        repoId,
        pending.question,
        pending.history,
        pending.preview.payload_hash,
      );
      setMessages((current) => [
        ...current,
        {
          id: nextId.current++,
          role: "user",
          content: pending.question,
        },
        {
          id: nextId.current++,
          role: "assistant",
          content: result.answer.direct_answer,
          result,
        },
      ]);
      setDraft("");
      setPending(null);
      setStatusToken((value) => value + 1);
    } catch (caught) {
      setActionError(
        caught instanceof ApiError
          ? friendlyAIError(caught.code, caught.message)
          : errorMessage(caught),
      );
    } finally {
      setAsking(false);
    }
  };

  const revokeConsent = useCallback(async () => {
    if (!repoId) {
      return;
    }
    try {
      setStatus(await revokeAIConsent(repoId));
      setActionError(null);
    } catch (caught) {
      setActionError(errorMessage(caught));
    }
  }, [repoId]);

  const clearConversation = () => {
    setMessages([]);
    setPending(null);
    setActionError(null);
  };

  if (reposLoading && repositories.length === 0) {
    return (
      <Panel className="p-6">
        <Skeleton className="h-9 w-56" />
        <Skeleton className="mt-4 h-[460px] w-full" />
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
          icon={<Icon name="sparkles" className="size-5" />}
          title="No repositories yet"
          description="Import and index a repository before asking questions about its source."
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

  const banner = statusBanner(status);
  const busy = previewLoading || asking;

  return (
    <div className="space-y-4">
      <Panel className="p-3">
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-[11px] text-ink-faint">
            <span className="sr-only">Repository</span>
            <select
              value={repository.id}
              onChange={(event) => selectRepository(event.target.value)}
              aria-label="Assistant repository"
              className="h-8 max-w-[240px] rounded-lg border border-line bg-surface px-2 text-[11px] text-ink focus:border-accent/60 focus:outline-none"
            >
              {repositories.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
          <span className="text-[10px] text-ink-faint">
            generation {repository.index_generation} · {formatCount(repository.file_count)} files
          </span>
          <div className="ml-auto flex items-center gap-1">
            {status?.consented ? (
              <Button variant="ghost" size="sm" onClick={() => void revokeConsent()}>
                <Icon name="shield" className="size-3.5" />
                Revoke consent
              </Button>
            ) : null}
            {messages.length > 0 ? (
              <Button variant="ghost" size="sm" onClick={clearConversation}>
                <Icon name="trash" className="size-3.5" />
                Clear
              </Button>
            ) : null}
          </div>
        </div>
        {banner ? (
          <p className={cn("mt-2 rounded-lg border px-3 py-2 text-[11px] leading-5", banner.tone)}>
            {banner.text}
          </p>
        ) : null}
        {statusError ? (
          <p role="alert" className="mt-2 text-[11px] text-danger">
            {statusError}
          </p>
        ) : null}
      </Panel>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <Panel className="flex min-h-[620px] flex-col overflow-hidden">
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
            {messages.length === 0 ? (
              <div className="mx-auto flex max-w-xl flex-col items-center py-8 text-center">
                <span className="flex size-12 items-center justify-center rounded-xl border border-line bg-surface-raised text-accent">
                  <Icon name="sparkles" className="size-5" />
                </span>
                <h2 className="mt-4 text-sm font-medium text-ink">Ask this repository</h2>
                <p className="mt-1.5 max-w-md text-[12px] leading-5 text-ink-faint">
                  Answers use validated source evidence. Every citation opens the exact file and line range.
                </p>
                <div className="mt-5 grid w-full gap-2 sm:grid-cols-2">
                  {SUGGESTIONS.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      onClick={() => setDraft(suggestion)}
                      className="rounded-lg border border-line bg-canvas/40 p-2.5 text-left text-[11px] leading-5 text-ink-muted transition-colors hover:border-line-strong hover:bg-surface-hover hover:text-ink"
                    >
                      {suggestion}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((message) =>
                message.role === "user" ? (
                  <div key={message.id} className="flex justify-end">
                    <p className="max-w-[85%] rounded-2xl rounded-br-md bg-accent/15 px-3.5 py-2.5 text-[12px] leading-5 text-ink">
                      {message.content}
                    </p>
                  </div>
                ) : message.result ? (
                  <AnswerCard key={message.id} result={message.result} repoId={repository.id} />
                ) : null,
              )
            )}
            {previewLoading ? (
              <div className="space-y-2">
                <p className="text-[10px] uppercase tracking-wide text-ink-faint">Building evidence…</p>
                <AnswerSkeleton />
              </div>
            ) : null}
            {asking ? (
              <div className="space-y-2">
                <p className="text-[10px] uppercase tracking-wide text-ink-faint">
                  Waiting for the configured provider…
                </p>
                <AnswerSkeleton />
              </div>
            ) : null}
            <div ref={messagesEnd} />
          </div>

          {actionError ? (
            <p
              role="alert"
              className="mx-4 mb-2 rounded-lg border border-danger/30 bg-danger/10 p-2.5 text-[11px] leading-5 text-danger"
            >
              {actionError}
            </p>
          ) : null}

          <form onSubmit={submitQuestion} className="border-t border-line p-3">
            <div className="flex items-end gap-2">
              <textarea
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                placeholder="Ask about a file, symbol, flow, or dependency…"
                aria-label="Question for the repository"
                rows={2}
                maxLength={1000}
                disabled={busy}
                className="min-h-10 flex-1 resize-y rounded-lg border border-line bg-canvas px-3 py-2 text-[12px] leading-5 text-ink placeholder:text-ink-faint focus:border-accent/60 focus:outline-none disabled:opacity-60"
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    void submitQuestion();
                  }
                }}
              />
              <Button type="submit" disabled={busy || draft.trim().length === 0}>
                <Icon name="arrow-right" className="size-3.5" />
                {previewLoading ? "Reviewing…" : "Review"}
              </Button>
            </div>
            <p className="mt-1.5 text-[10px] text-ink-faint">
              Source is not sent until you review and confirm. AI is disabled by default.
            </p>
          </form>
        </Panel>

        <Panel className="h-fit p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-medium text-ink">Session</h2>
            <Badge tone={status?.consent_current ? "ok" : "neutral"}>
              {status?.consent_current ? "Consent current" : "No active consent"}
            </Badge>
          </div>
          {status ? (
            <dl className="mt-3 space-y-2 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <dt className="text-ink-faint">Provider</dt>
                <dd className="truncate text-right font-mono text-ink-muted">
                  {status.provider}
                  {status.model ? `/${status.model}` : ""}
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-ink-faint">Context budget</dt>
                <dd className="font-mono text-ink-muted">
                  {formatCount(status.limits.context_tokens)} tokens
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-ink-faint">Output limit</dt>
                <dd className="font-mono text-ink-muted">
                  {formatCount(status.limits.output_tokens)} tokens
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-ink-faint">Timeout</dt>
                <dd className="font-mono text-ink-muted">{status.limits.timeout_seconds}s</dd>
              </div>
            </dl>
          ) : (
            <p className="mt-3 text-[11px] text-ink-faint">Loading AI status…</p>
          )}
          <p className="mt-4 border-t border-line pt-3 text-[10px] leading-4 text-ink-faint">
            Provider configuration and API keys stay in the backend environment. The browser never receives
            keys.
          </p>
        </Panel>
      </div>

      {pending && status ? (
        <PreviewDialog
          key={pending.preview.payload_hash}
          preview={pending.preview}
          status={status}
          asking={asking}
          error={actionError}
          onCancel={() => {
            if (!asking) {
              setPending(null);
              setActionError(null);
            }
          }}
          onConfirm={() => void confirmSend()}
        />
      ) : null}
    </div>
  );
}
