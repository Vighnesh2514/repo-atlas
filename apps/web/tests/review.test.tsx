import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ReviewPanel } from "@/components/changes/review-panel";
import type { GitStatus } from "@/lib/api/git";
import { installFetch, jsonResponse } from "./mock-api";

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: { href: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

const GIT_STATUS = { available: true } as unknown as GitStatus;

const REVIEW_STATUS = {
  repo_id: 1,
  ai: {
    enabled: true,
    configured: true,
    provider: "mock",
    model: "mock-model",
    local: true,
    config_error: null,
    limits: {
      context_tokens: 6000,
      output_tokens: 800,
      timeout_seconds: 30,
      max_retries: 1,
      temperature: 0.1,
    },
  },
  consent: {
    required: false,
    consented: true,
    current: true,
    consented_at: "2026-11-27T10:00:00Z",
    config_fingerprint: "sha256:" + "a".repeat(64),
  },
  review: {
    can_review: true,
    blocking_reasons: [],
    scopes: ["working", "staged", "unstaged"],
    categories: ["correctness", "security"],
    severities: ["critical", "high", "medium", "low", "info"],
    statuses: ["confirmed", "potential", "recommendation"],
    confidences: ["high", "medium", "low"],
    limits: {
      max_changed_files: 20,
      max_evidence: 20,
      max_findings: 20,
      max_direct_dependents: 5,
      max_tests: 5,
      max_depth: 3,
    },
  },
  index: {
    generation: 1,
    last_indexed_at: "2026-11-27T10:00:00Z",
    status: "ready",
  },
};

const EVIDENCE = {
  id: "rev:abc123",
  path: "auth.py",
  file_id: 1,
  start_line: 1,
  end_line: 2,
  language: "python",
  evidence_type: "changed_hunk",
  symbol_name: "login",
  revision: "working",
  relation: "changed",
  snippet: "def login(user):\n    return user == 'bobby'",
  truncated: false,
};

const DEPENDENT_EVIDENCE = {
  ...EVIDENCE,
  id: "rev:dep123",
  path: "app.py",
  file_id: 2,
  evidence_type: "dependent_context",
  symbol_name: null,
  relation: "dependent",
  snippet: "from auth import login",
};

const PREVIEW = {
  repo_id: 1,
  scope: "working",
  git: { branch: "main", head: "abc", head_short: "abc", detached: false, empty_repo: false, base_revision: "HEAD" },
  freshness: {
    state: "partially_current",
    message: "1 indexed file(s) differ from the working tree.",
    content_verified: false,
    stale_files: [{ path: "auth.py", reason: "content differs", components: ["ast", "symbols"] }],
  },
  can_send: true,
  blocking_reasons: [],
  provider: { name: "mock", model: "mock-model", local: true },
  consent: {
    required: false,
    consented: true,
    current: true,
    consented_at: "2026-11-27T10:00:00Z",
    config_fingerprint: "sha256:" + "a".repeat(64),
  },
  evidence: [EVIDENCE, DEPENDENT_EVIDENCE],
  excluded_evidence: [],
  changed_files: [
    {
      path: "auth.py",
      old_path: null,
      change_type: "modified",
      staged: false,
      unstaged: true,
      untracked: false,
      binary: false,
      indexed: true,
      symbol_analysis: { status: "complete", counts: { total: 1 } },
    },
  ],
  changed_symbols: [
    {
      path: "auth.py",
      old_path: null,
      name: "login",
      qualname: "login",
      kind: "function",
      change: "modified",
      start_line: 1,
      end_line: 2,
      ambiguous: false,
    },
  ],
  impact: {
    direct_dependents: [
      {
        path: "app.py",
        depth: 1,
        direct: true,
        confidence: "verified",
        relationship: "direct_file_import",
        dependency_chain: ["auth.py", "app.py"],
      },
    ],
    indirect_dependents: [],
    suggested_tests: [
      {
        path: "tests/test_auth.py",
        evidence: "discovered",
        reasons: ["Path or filename matches a test discovery heuristic"],
        confidence: "verified",
        direct: true,
        depth: 1,
        dependency_chain: ["auth.py", "tests/test_auth.py"],
      },
    ],
    dependency_chains: [
      {
        seed_path: "auth.py",
        dependent_path: "app.py",
        chain: ["auth.py", "app.py"],
        depth: 1,
        confidence: "verified",
        relationship: "direct_file_import",
      },
    ],
    cycle_groups: [],
  },
  summary: {
    changed_file_count: 1,
    changed_symbol_count: 1,
    evidence_count: 2,
    direct_dependents: 1,
    indirect_dependents: 0,
    suggested_tests: 1,
    freshness_state: "partially_current",
  },
  context: {
    generation: 1,
    evidence_count: 2,
    estimated_tokens: 900,
    completeness: "partial",
    freshness_state: "partially_current",
    content_verified: false,
    warnings: ["Index freshness is partially_current."],
  },
  messages: [
    { role: "system", content: "grounded review instructions" },
    { role: "user", content: "EVIDENCE_UNTRUSTED:\nrev:abc123" },
  ],
  estimated_prompt_tokens: 900,
  max_context_tokens: 6000,
  max_output_tokens: 800,
  payload_hash: "sha256:" + "b".repeat(64),
  structural_facts: ["Review scope: working.", "Changed files in scope: 1."],
  limitations: ["No test was executed."],
  warnings: ["Index freshness is partially_current. Dependency evidence may be stale."],
};

const CITATION = {
  evidence_id: EVIDENCE.id,
  path: "auth.py",
  start_line: 1,
  end_line: 2,
  revision: "working",
  evidence_type: "changed_hunk",
  symbol: "login",
};

const RESULT = {
  repo_id: 1,
  generation: 1,
  scope: "working",
  status: "reviewed",
  findings: [
    {
      id: "find:123",
      category: "correctness",
      severity: "high",
      confidence: "high",
      status: "confirmed",
      title: "Authentication comparison changed",
      explanation: "The changed comparison returns a different expected user.",
      why_it_matters: "Login may accept or reject the wrong account.",
      remediation: "Validate the comparison and add a regression test.",
      path: "auth.py",
      start_line: 1,
      end_line: 2,
      revision: "working",
      evidence_ids: [EVIDENCE.id],
      citations: [CITATION],
    },
  ],
  citations: [CITATION],
  warnings: ["Removed 1 citation that was not in the supplied evidence."],
  summary: {
    total: 1,
    by_severity: { critical: 0, high: 1, medium: 0, low: 0, info: 0 },
    by_status: { confirmed: 1, potential: 0, recommendation: 0 },
    by_category: { correctness: 1 },
  },
  missing_context: null,
  git: PREVIEW.git,
  freshness: PREVIEW.freshness,
  evidence: PREVIEW.evidence,
  excluded_evidence: [],
  evidence_ids: [EVIDENCE.id, DEPENDENT_EVIDENCE.id],
  context: PREVIEW.context,
  summary_context: {
    changed_file_count: 1,
    changed_symbol_count: 1,
    direct_dependents: 1,
    indirect_dependents: 0,
    suggested_tests: 1,
  },
  limitations: PREVIEW.limitations,
  provider: PREVIEW.provider,
  usage: {
    prompt_tokens: 900,
    completion_tokens: 200,
    total_tokens: 1100,
    estimated: false,
  },
  preview_hash: PREVIEW.payload_hash,
  max_output_tokens: 800,
  report_id: "rep_" + "a".repeat(32),
};

function routes(options: {
  status?: Record<string, unknown>;
  preview?: Record<string, unknown>;
  result?: Record<string, unknown>;
} = {}) {
  let previewCalls = 0;
  let executeCalls = 0;
  return {
    previewCalls: () => previewCalls,
    executeCalls: () => executeCalls,
    handlers: [
      (url: string, init?: RequestInit) => {
        const parsed = new URL(url, "http://local");
        if (parsed.pathname === "/api/v1/repos/1/review/status") {
          return jsonResponse(options.status ?? REVIEW_STATUS);
        }
        if (parsed.pathname === "/api/v1/repos/1/review/preview" && init?.method === "POST") {
          previewCalls += 1;
          return jsonResponse(options.preview ?? PREVIEW);
        }
        if (parsed.pathname === "/api/v1/repos/1/review" && init?.method === "POST") {
          executeCalls += 1;
          return jsonResponse(options.result ?? RESULT);
        }
        if (
          parsed.pathname.startsWith("/api/v1/repos/1/review/reports/") &&
          !init?.method
        ) {
          return new Response("# RepoAtlas Review Report\n\n## Findings\n\n- Example", {
            status: 200,
            headers: {
              "content-type": "text/markdown; charset=utf-8",
              "content-disposition":
                'attachment; filename="repoatlas-review-sample.md"',
            },
          });
        }
        if (parsed.pathname === "/api/v1/repos/1/ai/consent" && init?.method === "POST") {
          return jsonResponse({
            enabled: true,
            configured: true,
            provider: "mock",
            model: "mock-model",
            local: true,
            config_error: null,
            consent_required: false,
            consented: true,
            consent_current: true,
            consented_at: "2026-11-27T10:00:00Z",
            consented_provider: "mock",
            consented_model: "mock-model",
            config_fingerprint: "sha256:" + "a".repeat(64),
            limits: REVIEW_STATUS.ai.limits,
          });
        }
        return undefined;
      },
    ],
  };
}

describe("ReviewPanel", () => {
  afterEach(() => {
    sessionStorage.clear();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("previews exact evidence locally and renders validated findings", async () => {
    const mock = routes();
    installFetch(mock.handlers);
    const view = render(<ReviewPanel repoId={1} status={GIT_STATUS} />);

    expect(await screen.findByText(/Ready with mock\/mock-model/)).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole("button", { name: "Review changes" })[0]);

    expect(await screen.findByText("Review before sending")).toBeInTheDocument();
    expect(screen.getByText("auth.py")).toBeInTheDocument();
    expect(screen.getByText(/EVIDENCE_UNTRUSTED/)).toBeInTheDocument();
    expect(screen.getByText(/partially current/)).toBeInTheDocument();
    expect(mock.previewCalls()).toBe(1);
    expect(mock.executeCalls()).toBe(0);

    await userEvent.click(screen.getByRole("button", { name: "Send review" }));

    expect(await screen.findByText("Authentication comparison changed")).toBeInTheDocument();
    expect(screen.getByText("confirmed")).toBeInTheDocument();
    expect(screen.getByText("correctness")).toBeInTheDocument();
    expect(screen.getByText("high confidence")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "open" })).toHaveAttribute(
      "href",
      "/explorer?repo=1&path=auth.py&line=1&endLine=2",
    );
    expect(mock.executeCalls()).toBe(1);

    view.rerender(<ReviewPanel repoId={1} status={GIT_STATUS} dataVersion={1} />);
    expect(
      await screen.findByText(/Git changes were refreshed after this review/),
    ).toBeInTheDocument();
  });

  it("restores a completed review in the same browser tab", async () => {
    const mock = routes();
    installFetch(mock.handlers);
    const view = render(<ReviewPanel repoId={1} status={GIT_STATUS} />);

    await userEvent.click(
      (await screen.findAllByRole("button", { name: "Review changes" }))[0],
    );
    await userEvent.click(await screen.findByRole("button", { name: "Send review" }));
    expect(await screen.findByText("Authentication comparison changed")).toBeInTheDocument();

    view.unmount();
    render(<ReviewPanel repoId={1} status={GIT_STATUS} />);

    expect(await screen.findByText("Authentication comparison changed")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /export markdown/i })).toBeEnabled();
    expect(screen.getByText(/rep_/)).toBeInTheDocument();
  });

  it("marks a restored review stale when Git state changes", async () => {
    const mock = routes();
    installFetch(mock.handlers);
    const view = render(<ReviewPanel repoId={1} status={GIT_STATUS} />);

    await userEvent.click(
      (await screen.findAllByRole("button", { name: "Review changes" }))[0],
    );
    await userEvent.click(await screen.findByRole("button", { name: "Send review" }));
    expect(await screen.findByText("Authentication comparison changed")).toBeInTheDocument();
    view.unmount();

    const changed = {
      ...GIT_STATUS,
      head: "f".repeat(40),
      dirty: !GIT_STATUS.dirty,
    };
    render(<ReviewPanel repoId={1} status={changed} />);

    expect(
      await screen.findByText(/Git changes were refreshed after this review/),
    ).toBeInTheDocument();
  });

  it("downloads a validated Markdown report with a safe filename", async () => {
    const mock = routes();
    installFetch(mock.handlers);
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        expect(this.download).toBe("repoatlas-review-sample.md");
      });
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      value: vi.fn(() => "blob:report"),
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      value: vi.fn(),
    });

    render(<ReviewPanel repoId={1} status={GIT_STATUS} />);
    await screen.findByText(/Ready with mock\/mock-model/);
    await userEvent.click(screen.getAllByRole("button", { name: "Review changes" })[0]);
    await screen.findByText("Review before sending");
    await userEvent.click(screen.getByRole("button", { name: "Send review" }));
    await screen.findByText("Authentication comparison changed");

    await userEvent.click(screen.getByRole("button", { name: "Export Markdown" }));

    await waitFor(() => expect(click).toHaveBeenCalled());
    const reportCall = mock.handlers[0](
      "/api/v1/repos/1/review/reports/rep_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa?format=markdown",
      undefined,
    );
    expect(reportCall).toBeInstanceOf(Response);
  });

  it("requires consent acknowledgement before sending", async () => {
    const preview = {
      ...PREVIEW,
      can_send: false,
      blocking_reasons: ["ai_consent_required"],
      consent: { ...PREVIEW.consent, required: true, consented: false, current: false },
    };
    installFetch(routes({ preview }).handlers);
    render(<ReviewPanel repoId={1} status={GIT_STATUS} />);
    await screen.findByText(/Ready with mock\/mock-model/);

    await userEvent.click(screen.getAllByRole("button", { name: "Review changes" })[0]);
    const send = await screen.findByRole("button", { name: "Consent and review" });
    expect(send).toBeDisabled();

    await userEvent.click(screen.getByRole("checkbox"));
    expect(send).toBeEnabled();
  });

  it("shows a clear insufficient-evidence state", async () => {
    const preview = {
      ...PREVIEW,
      can_send: false,
      blocking_reasons: ["no_changes_in_scope"],
      evidence: [],
      changed_files: [],
      changed_symbols: [],
    };
    installFetch(routes({ preview }).handlers);
    render(<ReviewPanel repoId={1} status={GIT_STATUS} />);
    await screen.findByText(/Ready with mock\/mock-model/);

    await userEvent.click(screen.getAllByRole("button", { name: "Review changes" })[0]);

    expect(await screen.findByText("This review cannot be sent yet.")).toBeInTheDocument();
    expect(screen.getByText("There are no changes in the selected review scope.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send review" })).toBeDisabled();
  });
});
