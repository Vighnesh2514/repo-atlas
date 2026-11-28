# Phase 8.4 — Review Reports

**Status:** complete (27 November 2026)
**Prerequisite:** Phases 1–8.3 at `818935c`
**Scope:** validated Markdown and JSON export of completed grounded AI code reviews

Phase 8.4 adds portable report export to the existing `/changes` review workflow. It reuses the
validated Phase 8.3 findings, citations, changed files/symbols, dependency context, Git metadata and
freshness state. It does not call the AI provider, run tests, modify code or persist reports.

No database migration, dependency or heavyweight infrastructure was added.

---

## 1. Features

- Export a completed review as Markdown or versioned JSON.
- Preserve:
  - repository identity (without absolute paths);
  - Git branch/HEAD/base revision;
  - review scope and generation;
  - changed files and change types;
  - changed symbols where available;
  - finding severity, category, confidence and confirmed/potential/recommendation status;
  - finding explanation, impact, remediation and backend-validated citations;
  - dependency impact, chains and suggested tests with reasons;
  - freshness state and stale-file details;
  - warnings, partial/truncated state and limitations.
- Revalidate the cached review before export:
  - repository ownership and the original repository-root identity;
  - evidence IDs and deterministic evidence fingerprints;
  - finding/citation paths and line ranges;
  - finding classifications and confidence.
- Apply secret detection to the generated report.
- Bound report size, changed files, symbols, findings, chains and tests.
- Sanitize download filenames and prevent path traversal.
- No source snippets are included in reports; citations contain paths, revisions and line ranges only.
- Reports are generated only from validated `reviewed` or `no_findings` results.
- Reports are held only in a bounded in-memory cache; no report is persisted to SQLite or disk.
- Frontend export controls with loading/error states, meaningful filenames and download-only behavior.

---

## 2. Architecture

New files:

```text
apps/api/app/ai/review_report_store.py   bounded in-memory validated review cache
apps/api/app/ai/review_report.py         revalidation + Markdown/JSON report generation
```

Extended:

```text
apps/api/app/ai/review.py                registers a report id after validated execution
apps/api/app/api/v1/review.py             report download endpoint and report_id response field
apps/web/lib/api/review.ts                report download client and report_id parsing
apps/web/components/changes/review-panel.tsx export controls
```

The AI review engine is not duplicated. Export operates on the exact validated review result and
review context that execution produced. The cache is keyed by `(repo_id, report_id)` with a one-hour
TTL and a 100-report cap. Cached reports retain a normalized repository-root identity, and repository
deletion clears its cached reports. This prevents an old report from becoming exportable if SQLite
reuses a repository id.

---

## 3. API

Execution returns an optional `report_id` alongside the validated findings. It is present only for
`reviewed` and `no_findings` results; malformed or insufficient results are not exportable.

```text
GET /api/v1/repos/{repo_id}/review/reports/{report_id}?format=markdown
GET /api/v1/repos/{repo_id}/review/reports/{report_id}?format=json
```

Response:

- `text/markdown; charset=utf-8` or `application/json; charset=utf-8`;
- `Content-Disposition: attachment; filename="repoatlas-review-<repo>-<id>.md|json"`;
- `Cache-Control: no-store`;
- `X-Content-Type-Options: nosniff`.

Errors:

- `404 review_report_not_found` for expired/unknown reports or the wrong repository;
- `409 review_report_invalid` for tampered/unsafe evidence or locations;
- `403 review_report_sensitive` when generated content matches credential patterns;
- `413 review_report_too_large` when the bounded report size is exceeded.

---

## 4. JSON schema (v1.0)

Top-level fields:

```json
{
  "schema_version": "1.0",
  "report": {
    "report_id": "rep_...",
    "generated_at": "ISO-8601",
    "reviewed_at": "ISO-8601",
    "status": "reviewed | no_findings",
    "partial": true,
    "truncated": false
  },
  "repository": { "id": 1, "name": "repo-name" },
  "git": {
    "branch": "...",
    "head": "...",
    "head_short": "...",
    "detached": false,
    "empty_repo": false,
    "base_revision": "HEAD"
  },
  "review": {
    "scope": "working | staged | unstaged",
    "status": "...",
    "generation": 1,
    "preview_hash": "sha256:...",
    "context": {},
    "summary_context": {}
  },
  "changed_files": [],
  "changed_symbols": [],
  "summary": {},
  "findings": [],
  "citations": [],
  "dependency_impact": {
    "direct_dependents": [],
    "indirect_dependents": [],
    "dependency_chains": [],
    "cycle_groups": []
  },
  "suggested_tests": [],
  "freshness": {},
  "warnings": [],
  "limitations": []
}
```

JSON is serialized with sorted keys and stable structure. Reports contain no API keys, provider base
URLs, absolute repository paths or source snippets.

---

## 5. Markdown structure

Markdown includes:

1. Report title and metadata table (repository, report ID, generated/reviewed timestamps, scope,
   branch, HEAD, base revision, freshness, partial/truncated state).
2. Review summary and severity counts.
3. Changed files table.
4. Changed symbols table.
5. Findings grouped by severity, with status, category, confidence, location, explanation, impact,
   remediation and evidence citations.
6. Dependency impact and chains.
7. Suggested tests and reasons.
8. Freshness and stale-file details.
9. Warnings.
10. Limitations.

Paths appear as repository-relative code spans with line ranges; `HEAD` evidence is labelled.

---

## 6. Revalidation and security

Before rendering, export:

- loads the report from the in-memory cache by `(repo_id, report_id)`;
- confirms the result belongs to the repository;
- resolves every evidence, changed-file, symbol, dependent and test path inside the registered root;
- rejects absolute paths, drive prefixes, traversal and invalid line ranges;
- recomputes each evidence ID from relation, revision, path and line range;
- ensures every finding and citation references a known evidence ID;
- ensures finding locations match their primary evidence;
- preserves original classification/confidence and never promotes findings;
- checks the report text against the existing credential-pattern detector;
- enforces count and character bounds;
- sanitizes download filenames.

No backend file is written. No report is uploaded or transmitted by RepoAtlas. The browser receives the
download content from the same-origin API only when the user requests it.

---

## 7. Tests

Backend report tests cover:

- Markdown report content and section structure;
- JSON schema version and required fields;
- empty findings;
- multiple severities and status classifications;
- evidence references and citations;
- missing/malformed review/export data;
- partial and stale freshness;
- truncated state preservation;
- credential-shaped report content;
- absolute-path exclusion;
- filename sanitization;
- report size bounds;
- repository isolation;
- tampered evidence rejection.

Frontend tests cover:

- Markdown download from a validated review;
- safe filename handling;
- export buttons disabled for non-exportable results;
- existing review preview/consent/finding rendering.

Final verification (27 November 2026):

```text
Python compileall:        exit 0
Backend full suite:       388 passed
Frontend full suite:      17 files, 91 tests passed
TypeScript (tsc --noEmit): exit 0
ESLint:                   exit 0
Production build:         exit 0
git diff --check:         exit 0
```


---

## 8. Known limitations

1. Reports are held only in a bounded in-memory cache. A server restart, cache eviction or one-hour
   TTL requires the user to run the review again.
2. Reports preserve the reviewed snapshot; if the repository changes afterwards, export adds a
   generation warning and marks the report partial rather than re-running review.
3. Source snippets are intentionally excluded; citations provide paths, revisions and line ranges.
4. Findings are the validated output of a model review, not independently proven vulnerabilities.
5. Export bounds may omit large changed-file/symbol sets; partial/truncated flags are preserved.
6. No report upload, sharing service, scheduled export or history database is implemented.
7. No in-app Markdown/JSON preview modal is included; export downloads the generated content directly.
