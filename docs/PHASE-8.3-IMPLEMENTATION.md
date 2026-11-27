# Phase 8.3 — Grounded AI Code Review

**Status:** complete (27 November 2026)
**Prerequisite:** Phases 1–8.2 at `1781fa4`
**Scope:** preview-first, explicitly consented AI review of the current Git change set with
backend-validated evidence citations

Phase 8.3 adds a review workflow to the existing `/changes` workspace. It reuses the Phase 5.3–6
provider/consent infrastructure, Phase 5.2 evidence snapshots, Phase 8.1 Git inspection and Phase 8.2
change impact. It does not execute tests, modify code, fetch URLs, run Git write commands, or persist
review conversations/findings.

No database migration, dependency or heavyweight infrastructure was added.

---

## 1. Features

- Review input from staged, unstaged or combined working-tree changes.
- Added, modified, deleted and renamed files with preserved `old_path`.
- Changed symbols from Phase 8.2 where available.
- Direct/transitive dependents, dependency chains and suggested tests as review context.
- Backend-built source evidence:
  - changed hunks and changed symbol ranges;
  - direct/transitive dependent context;
  - suggested test context;
  - `HEAD` evidence for deleted files.
- Stable backend-generated evidence IDs.
- Exact provider-payload preview. Preview never calls the provider.
- Reuse of existing per-repository consent, configuration fingerprinting and provider abstraction.
- Structured findings with category, severity, confidence, status, title, explanation, impact,
  remediation, source location and supporting evidence.
- CONFIRMED / POTENTIAL / RECOMMENDATION separation. Confirmed findings must cite changed source
  evidence; unsupported confirmations are downgraded.
- Backend citation validation. Model-supplied paths and line numbers are ignored.
- Findings grouped by severity in a review interface integrated into `/changes`.
- Clear blocked, stale, insufficient-evidence, malformed-output and provider-error states.
- Bounded review context, evidence, findings and provider output.

---

## 2. Architecture

New files:

```text
apps/api/app/ai/review.py            review status, preview and execution orchestration
apps/api/app/ai/review_evidence.py   bounded review evidence builder
apps/api/app/ai/review_prompt.py     review system prompt and payload hash
apps/api/app/ai/review_findings.py   structured finding parsing and citation validation
apps/api/app/api/v1/review.py        review endpoints and response models
apps/api/tests/test_ai_review.py     backend review tests

apps/web/lib/api/review.ts           typed review client and runtime validation
apps/web/components/changes/review-panel.tsx  preview dialog and findings workspace
apps/web/tests/review.test.tsx       frontend review tests
```

Reused:

```text
app/ai/config.py             provider configuration and fingerprint
app/ai/consent.py            per-repository consent record
app/ai/providers/            provider factory and normalized errors
app/ai/answers.py            structured JSON extraction
app/services/evidence.py     live source snapshots and secret/binary checks
app/analysis/change_impact.py changed symbols and dependency impact
app/git/                     exact-root Git isolation and bounded diffs
```

No review data is stored in SQLite. The only write is the existing consent record when the user
explicitly grants it through the Phase 6 endpoint.

---

## 3. API

```text
GET  /api/v1/repos/{repo_id}/review/status
POST /api/v1/repos/{repo_id}/review/preview   { "scope": "working" | "staged" | "unstaged" }
POST /api/v1/repos/{repo_id}/review           { "scope": ..., "preview_hash": "sha256:..." }
```

Status returns AI enabled/configured/provider/model/local state, consent state, configuration
fingerprint, capabilities, categories/severities/statuses/confidences and review limits.

Preview returns:

- Git base/branch/HEAD and review scope;
- freshness state and stale file warnings;
- changed files and changed symbols;
- dependency/test context and counts;
- full evidence with snippets and stable IDs;
- excluded evidence reasons;
- exact system/user provider messages;
- token estimate, limits and payload hash;
- consent state and blocking reasons.

Execution requires enabled/configured AI, current consent and the exact preview hash. It revalidates
configuration/consent immediately before transmission and again after the provider returns. Any
changed repository evidence, generation or provider configuration returns a normalized stale-preview
error.

---

## 4. Data flow

```text
Git status + exact-root validation
  → Phase 8.2 change impact (bounded)
  → scope-filtered changed files and changed symbols
  → changed-hunk / symbol / dependent / test evidence
  → live source snapshots with secret and binary exclusions
  → review prompt + payload hash
  → preview response (no provider call)
  → explicit consent + preview confirmation
  → provider call
  → backend finding/citation validation
  → bounded review result
```

Deleted files use `HEAD` source evidence. Added/untracked files use working-tree evidence. Binary,
sensitive, oversized, missing and excluded files are reported as unavailable with reasons.

---

## 5. Evidence and citation validation

Evidence is built only by the backend:

- changed files are resolved through the existing Git/impact services;
- source is read through `resolve_within_root` or bounded `git show HEAD:<path>`;
- secret-shaped full source and sensitive filenames are excluded;
- evidence IDs are deterministic hashes of relation, revision, path and line range;
- line ranges are clipped to the live snapshot and capped.

Model output is untrusted:

- only evidence IDs present in the current review context are accepted;
- model paths, files and line numbers are ignored;
- the backend derives every finding location from cited evidence;
- findings with no valid evidence are dropped;
- `confirmed` findings require changed-source evidence, otherwise they are downgraded to `potential`;
- invalid and cross-repository IDs are removed and reported as warnings;
- finding IDs are deterministic from normalized finding content and evidence IDs.

---

## 6. Privacy and consent

- AI remains disabled by default.
- The existing per-repository consent record and provider-configuration fingerprint are reused.
- Preview builds the exact provider payload but performs no provider call.
- Source is transmitted only after explicit consent and an explicit review confirmation carrying the
  current preview hash.
- Execution revalidates configuration and consent before provider execution and after it returns.
- Provider payload hash binds the review scope, processing generation, evidence and provider
  configuration fingerprint.
- API keys and base URLs never appear in previews, review responses or logs.
- Sensitive filenames, credential-shaped source and binary files are excluded from evidence.
- No review data or conversation is persisted.

---

## 7. Security decisions

- No shell execution, arbitrary filesystem access, URL fetching, remote Git operations or code changes.
- Repository source is treated as untrusted provider input.
- No cross-repository evidence: the allowed evidence set is built per repository and request.
- No automatic source transmission.
- Bounded: 20 changed files, 20 evidence items, 80 lines per evidence item, 24,000 evidence characters,
  3-depth/120-node/240-edge impact, 20 findings, 50 raw findings, provider context/output limits.
- Provider errors are normalized and never expose raw provider bodies or credentials.
- Git metadata isolation, path containment and existing secret scanning are preserved.

---

## 8. Tests

Backend `tests/test_ai_review.py` covers:

- preview without provider invocation and exact payload/evidence;
- consent requirement before execution;
- staged vs unstaged scope isolation;
- added, deleted and renamed files;
- valid structured findings and backend-derived locations;
- ignored model paths/line numbers;
- invalid and cross-repository evidence IDs;
- downgrade of unsupported confirmed findings;
- malformed and empty model output;
- provider timeout normalization;
- stale preview hash and filesystem changes;
- empty change set;
- secret-shaped changed source;
- bounded changed files/evidence;
- provider configuration changes invalidating previews.

Frontend `tests/review.test.tsx` covers:

- preview dialog without execution;
- exact provider payload and evidence display;
- consent acknowledgement gating;
- validated finding rendering with citation links;
- insufficient/empty review states.

Final verification (27 November 2026):

```text
Python compileall:        exit 0
Backend full suite:       377 passed
Frontend full suite:      17 files, 90 tests passed
TypeScript (tsc --noEmit): exit 0
ESLint:                   exit 0
Production build:         exit 0
git diff --check:         exit 0
```


---

## 9. Known limitations

1. Review is scoped to the current working-tree change set against `HEAD`; arbitrary base/branch
   comparisons are not implemented.
2. Evidence is bounded. Large change sets may omit context or changed files and are reported as
   partial rather than silently expanded.
3. Findings are model-generated leads validated against source evidence, not independently proven
   defects. CONFIRMED means directly supported by cited changed source, not exploitability.
4. Static dependencies are not runtime calls; no test is executed and no test result is claimed.
5. Symbol-level review relies on Phase 8.2 parsing and may be unavailable for unsupported, binary,
   secret, oversized or unparseable files.
6. A local process can still change files while a review request is in flight; post-provider evidence
   and configuration revalidation detects most races but no OS-level lock is held.
7. Review context is not cached or persisted; each preview/execution rebuilds it.
