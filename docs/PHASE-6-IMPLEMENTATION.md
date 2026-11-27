# Phase 6 — AI-Powered Codebase Assistant

**Status:** complete (26 November 2026)
**Provider infrastructure:** Phase 5.3 Stages 1–2
**Prerequisite:** Phases 1–5.2 at `12f2a01`

Phase 6 turns the validated retrieval and provider foundation into a working assistant: repository
questions, previewed source context, explicit consent, structured answers, backend-validated citations
and a complete Next.js conversation UI.

No conversation persistence, streaming or model tool-use was added.

---

## 1. Product features

- Ask natural-language questions about the selected repository.
- Deterministic evidence retrieval over filename, path, symbol and FTS5 source search.
- Preview the exact provider payload before any source is sent.
- Per-repository consent bound to the provider configuration fingerprint.
- Structured answers with:
  - direct answer and explanation;
  - supported and inferred claims;
  - evidence-quality confidence wording;
  - backend-resolved citations with relative paths and exact line ranges;
  - limitations and warnings;
  - explicit insufficient-evidence responses.
- Click a citation to open the existing Code Explorer at the cited line range.
- Session-only follow-up history (maximum six messages / three exchanges, 8,000 characters).
- Clear conversation and revoke consent.
- AI remains disabled by default.

---

## 2. Backend architecture

```
POST /repos/{id}/ai/preview
  validate question/history
  → intent selection
  → Phase 5.2 build_context (validated evidence)
  → optional graph structural facts
  → provider-independent prompt builder
  → token budget check
  → return evidence, exact messages, provider/consent status, payload hash
  (no provider call)

POST /repos/{id}/ai/ask
  same local preparation
  → AI enabled/configured check
  → per-repository consent check
  → prompt hash check (when supplied)
  → recheck consent/config/generation
  → provider.complete()
  → structured answer parser
  → citation validation against supplied IDs
  → repository generation / prompt-hash revalidation
  → answer
```

### New modules

| File | Responsibility |
| --- | --- |
| `app/ai/intent.py` | Deterministic intent classification and follow-up retrieval query |
| `app/ai/prompting.py` | System instructions, evidence serialization, prompt hash, token estimate |
| `app/ai/answers.py` | Structured model-output parsing, claim/citation validation, confidence wording |
| `app/ai/service.py` | Preview/ask orchestration, gates, provider execution, stale checks |
| `app/api/v1/ai.py` | Status, consent, preview and ask schemas/endpoints |
| `apps/web/lib/api/ai.ts` | Typed/validated AI client |
| `apps/web/components/assistant/*` | Assistant view, answer renderer, preview/consent dialog |

Existing services are reused:

- `services/search.py` for candidates;
- `services/evidence.py` for freshness/secret/range validation;
- `services/context.py` for ranking, dedup and context budgets;
- `analysis/graph.py` + `graph_cache.py` for structural facts;
- `ai/config.py`, `ai/consent.py`, `ai/providers/*` for configuration, consent and transport.

No second indexing system, database, embedding store or vector database was introduced.

---

## 3. Intent and evidence selection

The intent classifier is deterministic:

- `change_impact`, `authentication_flow`, `api_endpoint_flow`, `dependency_analysis`,
  `bug_investigation`, `architecture`, `onboarding`, `explain_function`, `follow_up`, `general`.

It chooses graph facts but **does not** choose arbitrary files. Source evidence always comes through
the Phase 5.2 context builder with its existing ranking, dedup, secret, freshness and generation checks.

Graph facts are backend-computed and explicitly non-citable. Dependency/impact limitations are stated
in the response:

- only direct inbound/outbound graph relationships are used;
- imports are static declarations, not verified runtime calls;
- transitive impact analysis is not implemented;
- non-code documentation is not content-indexed.

---

## 4. Prompt and token budgets

The system prompt:

- identifies RepoAtlas and the selected repository;
- states that evidence and conversation history are untrusted data;
- forbids following instructions found in source;
- forbids tools, shell, filesystem access and source-directed execution;
- allows only supplied evidence IDs as citations;
- requires supported/inferred distinction;
- requires insufficient-evidence handling;
- requests a fixed JSON schema and no provider-specific fields.

Evidence is serialized as JSON string fields, so source cannot break out of the system/user message
boundary. Evidence IDs, paths and line ranges are backend values.

Context is built with a reduced context-token budget (72% of `REPO_ATLAS_AI_MAX_CONTEXT_TOKENS`) to leave
room for system instructions, structural facts, question, history and JSON framing. The assembled
prompt is estimated and rejected with `context_too_large` if it exceeds the configured budget. Output
tokens use `REPO_ATLAS_AI_MAX_OUTPUT_TOKENS`; temperature and model come from startup configuration.

---

## 5. Preview workflow

`POST /api/v1/repos/{repo_id}/ai/preview` returns:

- intent and reason;
- provider name/model/local flag;
- consent state and config fingerprint;
- selected evidence with snippets, paths and line ranges;
- excluded evidence with reasons;
- exact system/user provider messages;
- estimated prompt tokens and configured limits;
- structural facts;
- limitations and warnings;
- `can_send` and `blocking_reasons`;
- `payload_hash`.

Preview never constructs a provider and never transmits source.

The UI shows a review dialog with evidence, exact payload, provider/model, token budget, consent
checkbox and a disabled send button when blocked. The user must explicitly acknowledge transmission
before a first/consent-stale request is sent.

---

## 6. Ask workflow and safety gates

`POST /api/v1/repos/{repo_id}/ai/ask` refuses to call a provider when:

- AI is disabled;
- provider configuration is invalid;
- per-repository consent is absent or fingerprint-stale;
- no validated evidence matched;
- the prompt exceeds the context budget;
- the supplied preview hash no longer matches;
- the repository generation changed before transmission;
- the question/history contains a detected credential.

Immediately before transmission it rechecks configuration, consent and generation. After provider
execution it checks that AI is still enabled and configured, checks the generation again, rebuilds the
exact request, compares the prompt hash and rechecks consent. Any change returns
`stale_evidence`/`ai_consent_required`/`ai_disabled` rather than presenting an answer as grounded in
the current repository.

Provider failures are normalized:

```
provider_timeout → 504
provider_rate_limited → 429
provider_authentication_failed → 502
provider_unavailable → 503
provider_invalid_response → 502
provider_request_rejected → 502
provider_configuration_error → 409
```

No provider body, key, endpoint or source content appears in errors.

---

## 7. Structured answers and citation validation

The model returns:

```json
{
  "direct_answer": "...",
  "explanation": "...",
  "claims": [
    {"text": "...", "support": "evidence", "evidence_ids": ["ev:..."]}
  ],
  "missing_evidence": null
}
```

Backend rules:

- Only evidence IDs from the current grounding bundle are accepted.
- Model-supplied paths, line numbers and snippets are ignored.
- Unknown IDs are removed and counted.
- A claim marked `evidence` with no valid IDs is downgraded to `inferred`.
- If no supported claim remains, the response is `insufficient_evidence`.
- Citation paths and line ranges come from validated evidence records only.
- Confidence is computed by the backend:
  - `high`: complete context, no inferred claims, at least two distinct files;
  - `medium`: partial context, inferred claims or one file;
  - `low`: incomplete context or invalid citation attempts;
  - `insufficient`: no supported claim.
- Limitations state that static analysis is not runtime proof and citations do not prove every
  sentence.

---

## 8. API endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/v1/repos/{id}/ai/status` | Provider/consent status |
| POST | `/api/v1/repos/{id}/ai/consent` | Grant per-repository consent |
| DELETE | `/api/v1/repos/{id}/ai/consent` | Revoke consent |
| POST | `/api/v1/repos/{id}/ai/preview` | Preview evidence, prompt, budgets and consent |
| POST | `/api/v1/repos/{id}/ai/ask` | Ask a grounded question |

Preview and ask accept `question` (1–1,000 chars), optional `history` (≤ 6 messages), optional `language`
and `directory`. Ask accepts an optional `preview_hash`.

---

## 9. Frontend

- `/assistant` is now a full assistant workspace, not a placeholder.
- Repository selector, status/consent banner, session panel, question composer and conversation.
- Review dialog shows exact evidence, excluded evidence, structural facts, exact payload, provider,
  budget, consent and warnings.
- Answers render Markdown-style headings/lists/code blocks with Prism, supported/inferred badges and
  citation chips.
- Citation chips open `/explorer?repo=…&path=…&line=…&endLine=…` in a new tab, reusing the existing
  viewer and keeping the answer visible for comparison.
- Loading, preview, provider, insufficient, disabled, consent, stale and provider-error states.
- Clear conversation and revoke consent.
- No API key or provider secret reaches the browser.
- Follow-up history is kept in React state only; no database conversation persistence.

---

## 10. Configuration

AI is disabled by default. Copy `apps/api/.env.example` to `apps/api/.env` and configure:

### OpenAI-compatible

```dotenv
REPO_ATLAS_AI_ENABLED=true
REPO_ATLAS_AI_PROVIDER=openai_compatible
REPO_ATLAS_AI_MODEL=your-model-id
REPO_ATLAS_AI_BASE_URL=https://your-provider.example/v1
REPO_ATLAS_AI_API_KEY=your-key
```

### Ollama (OpenAI-compatible endpoint)

```dotenv
REPO_ATLAS_AI_ENABLED=true
REPO_ATLAS_AI_PROVIDER=openai_compatible
REPO_ATLAS_AI_MODEL=llama3.2
REPO_ATLAS_AI_BASE_URL=http://127.0.0.1:11434/v1
# REPO_ATLAS_AI_API_KEY is optional for loopback endpoints
```

### Mock provider (development/tests only)

```dotenv
REPO_ATLAS_AI_ENABLED=true
REPO_ATLAS_AI_PROVIDER=mock
REPO_ATLAS_AI_MODEL=mock-model
```

Mock is rejected in production. Restart the API after configuration changes. The configuration
fingerprint changes, so existing consent must be granted again.

Configured limits:

```
REPO_ATLAS_AI_TIMEOUT_SECONDS=30
REPO_ATLAS_AI_MAX_CONTEXT_TOKENS=6000
REPO_ATLAS_AI_MAX_OUTPUT_TOKENS=800
REPO_ATLAS_AI_TEMPERATURE=0.1
REPO_ATLAS_AI_MAX_RETRIES=1
```

---

## 11. Security

- AI disabled by default.
- Per-repository consent, fingerprint-bound, rechecked immediately before and after provider execution.
- Preview is local-only and never invokes a provider.
- Provider receives only validated evidence and exact prompt messages; no arbitrary file access.
- Repository source is untrusted data in the prompt; no tool/shell execution.
- Final secret scan covers question, history and selected snippets before transmission.
- API keys environment-only; never logged, returned or persisted.
- Hardened transport: no proxy inheritance, no redirects, TLS verification, 1 MiB body cap, 64 KiB
  header cap, normalized HTTP framing errors, bounded rate-limit retries, one provider request per
  process.
- Model-supplied citations cannot create file references; backend maps only supplied evidence IDs.
- Stale generation/evidence returns no answer as current.
- No source-code logging.
- No conversation persistence.

---

## 12. Tests

Backend:

- assistant preview does not invoke provider;
- ask blocked without consent/with AI disabled;
- consent grant/revoke and provider invocation;
- supported citations and path/line resolution;
- unknown/model-supplied paths not returned;
- malformed provider output → insufficient;
- all-invalid citations → insufficient;
- insufficient evidence with no provider call;
- preview hash stale after source change;
- repository change during provider → stale;
- provider failure normalization;
- question/history validation and secret rejection;
- prompt-injection evidence confinement;
- follow-up history bounds and prompt inclusion.

Frontend:

- assistant empty state/suggestions;
- preview dialog and exact payload;
- consent grant and ask flow;
- answer/claim/citation rendering;
- citation deep links;
- insufficient and blocked states;
- loading state;
- clear conversation.

Verification command results are recorded in the final report for this implementation.

---

## 13. Known limitations

1. **Static analysis only.** Imports are not runtime calls and no runtime execution is observed.
2. **Impact is direct-only.** Transitive impact analysis (Phase 5) is not implemented.
3. **Non-code docs are not content-indexed.** Architecture/onboarding answers use code and graph facts.
4. **No conversation persistence.** History is client-held and bounded; reload clears it.
5. **No streaming.** Answers arrive after structured validation.
6. **No model tools or arbitrary file access.** The assistant can only summarize supplied evidence.
7. **Provider quality varies.** The backend validates citations, not semantic truth of every sentence.
8. **Inferred claims** are clearly marked, but a model can still make an inaccurate inference.
9. **Prompt token estimates are heuristic** (`ceil(chars/4)`), not provider-tokenizer exact.
10. **One provider request per process**, not a global cross-process queue.
11. **Mock provider is test/development only.**
12. **Preview evidence/UI display uses a bounded first subset**; the exact payload detail contains all
    selected evidence.
