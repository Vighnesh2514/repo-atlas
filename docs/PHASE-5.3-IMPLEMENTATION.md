# Phase 5.3 Stages 1–2 — AI Configuration, Consent and Provider Transport

**Date:** 26 November 2026
**Status:** Stages 1–2 complete. Stages 3–7 were delivered in Phase 6.
**Scope Stage 1:** AI configuration, provider validation, AI status and per-repository consent.
**Scope Stage 2:** provider protocol, mock provider, OpenAI-compatible adapter and hardened
standard-library transport. Prompt building, citations, streaming and source transmission followed in
Phase 6.

Architecture: [PHASE-5.3-ARCHITECTURE.md](PHASE-5.3-ARCHITECTURE.md).

---

## 1. What Stage 1 delivers

- AI is **disabled by default** (`REPO_ATLAS_AI_ENABLED=false`).
- Environment-only provider configuration validation.
- Safe provider configuration fingerprinting.
- `GET /api/v1/repos/{repo_id}/ai/status`.
- `POST /api/v1/repos/{repo_id}/ai/consent`.
- `DELETE /api/v1/repos/{repo_id}/ai/consent`.
- Consent is per repository and bound to the current configuration fingerprint.
- Repository deletion removes its consent row.
- API keys, base URLs, prompts and source are never returned or logged.
- 24 new backend tests; no database migration.

---

## 2. Files

### Created

| File | Purpose |
| --- | --- |
| `apps/api/app/ai/config.py` | AI configuration validation, local/remote classification, fingerprint |
| `apps/api/app/ai/consent.py` | Per-repository consent read/grant/revoke/delete |
| `apps/api/app/api/v1/ai.py` | AI status, consent grant and consent revoke endpoints |
| `apps/api/tests/test_ai_config.py` | 11 configuration unit tests |
| `apps/api/tests/test_ai_api.py` | 13 API/consent tests |
| `docs/PHASE-5.3-IMPLEMENTATION.md` | This Stage 1 record |

### Modified

| File | Change |
| --- | --- |
| `apps/api/app/core/config.py` | AI environment fields, float parser, startup parsing |
| `apps/api/app/api/router.py` | Register the AI router |
| `apps/api/app/services/repos.py` | Delete consent rows when a repository is deleted |
| `apps/api/app/ai/__init__.py` | Corrected Stage 1 scope docstring |
| `apps/api/.env.example` | Commented AI configuration examples |
| `README.md` | Status, capability, API and configuration entries |
| `docs/DEVELOPMENT_PLAN.md` | Stage 1 status |
| `docs/PHASE-5.3-ARCHITECTURE.md` | Approval record and Stage 1 notes |

No frontend files, provider transports or dependencies were added.

---

## 3. Configuration

New `Settings` fields, all read from the environment at startup:

| Variable | Default | Validation |
| --- | --- | --- |
| `REPO_ATLAS_AI_ENABLED` | `false` | Boolean |
| `REPO_ATLAS_AI_PROVIDER` | `none` | `none`, `mock`, `openai_compatible` |
| `REPO_ATLAS_AI_MODEL` | empty | Required for `openai_compatible`; defaults to `mock` for mock |
| `REPO_ATLAS_AI_BASE_URL` | empty | Required for `openai_compatible`; `https` remote, `http` loopback only |
| `REPO_ATLAS_AI_API_KEY` | empty | Environment only; required for remote providers; never serialized |
| `REPO_ATLAS_AI_TIMEOUT_SECONDS` | `30` | 5–120 |
| `REPO_ATLAS_AI_MAX_CONTEXT_TOKENS` | `6000` | 256–32,000 |
| `REPO_ATLAS_AI_MAX_OUTPUT_TOKENS` | `800` | 64–4,096 |
| `REPO_ATLAS_AI_TEMPERATURE` | `0.1` | 0.0–1.0 |
| `REPO_ATLAS_AI_MAX_RETRIES` | `1` | 0–2 |

Configuration is frozen at startup. Changes require a restart and invalidate consent through the
fingerprint.

Invalid boolean/integer/float environment values fail startup with a clear message. Invalid provider
combinations do **not** crash the app; they produce a safe `config_error` status and block consent.

### Provider validation matrix

| Configuration | Result |
| --- | --- |
| `enabled=false`, any provider | Disabled; no consent required; no claims of being configured |
| `enabled=true`, `provider=none` | `provider_not_configured` |
| `enabled=true`, unknown provider | `unsupported_provider` |
| `provider=mock`, production environment | `mock_provider_not_allowed` |
| `provider=mock`, test/development | Configured; local; model defaults to `mock` |
| `openai_compatible`, missing model | `model_required` |
| `openai_compatible`, missing URL | `base_url_required` |
| URL with credentials | `credentials_in_base_url` |
| Malformed URL / query / fragment | `invalid_base_url` |
| `http://` non-loopback host | `insecure_remote_endpoint` |
| `http://127.0.0.1`, `localhost`, `::1` | Allowed; classified local; API key optional |
| `https://` remote without API key | `api_key_required` |

`config_error` contains a stable code only — never the URL, key or provider response.

---

## 4. Configuration fingerprint

```
sha256(canonical JSON of {
  version, provider, model, base_url,
  timeout_seconds, max_context_tokens, max_output_tokens,
  temperature, max_retries
})
```

- Returned as `sha256:<64 hex>`.
- Excludes the API key deliberately: rotating a key does not require re-consent, while changing the
  provider, model, endpoint or limits does.
- Stable for identical configuration.
- Consent stores this fingerprint; status reports whether it is current.

---

## 5. Consent storage and lifecycle

Stored in the existing SQLite `settings` table:

```
key:        ai_consent:<repo_id>
value_json: {
  "version": 1,
  "provider": "mock",
  "model": "mock-model",
  "config_fingerprint": "sha256:...",
  "consented_at": "2026-11-26T..."
}
```

Rules:

- Consent is per repository; repo A's consent never applies to repo B.
- Granting requires AI enabled, a valid configuration, explicit acknowledgement and an exact
  fingerprint match.
- A changed fingerprint makes the stored consent non-current but keeps it visible for audit; a new
  grant overwrites it.
- Revoking deletes the row.
- Deleting a repository deletes its consent row in the same transaction.
- No source, prompt, endpoint or API key is stored.
- The `settings` table has no foreign key, so repository deletion performs the cleanup explicitly.

---

## 6. API contracts

All endpoints live under `/api/v1`.

### `GET /repos/{repo_id}/ai/status`

```json
{
  "enabled": true,
  "configured": true,
  "provider": "mock",
  "model": "mock-model",
  "local": true,
  "config_error": null,
  "consent_required": true,
  "consented": false,
  "consent_current": false,
  "consented_at": null,
  "consented_provider": null,
  "consented_model": null,
  "config_fingerprint": "sha256:...",
  "limits": {
    "context_tokens": 6000,
    "output_tokens": 800,
    "timeout_seconds": 30,
    "max_retries": 1,
    "temperature": 0.1
  }
}
```

Never returns the API key, base URL, prompt or source.

### `POST /repos/{repo_id}/ai/consent`

```json
{
  "config_fingerprint": "sha256:...",
  "acknowledge_source_transmission": true
}
```

Returns the same status payload after storing consent.

### `DELETE /repos/{repo_id}/ai/consent`

Deletes consent and returns the same status payload with `consented=false`.

### Safe errors

| Status | Code | Condition |
| --- | --- | --- |
| 400 | `consent_acknowledgement_required` | Acknowledgement is false |
| 404 | `repository_not_found` | Unknown repo |
| 409 | `ai_disabled` | AI disabled in the environment |
| 409 | `ai_not_configured` | Provider configuration invalid (safe reason code) |
| 409 | `consent_fingerprint_mismatch` | Fingerprint does not match current config |
| 422 | `validation_error` | Malformed fingerprint or body |

No error includes a key, endpoint, source path or provider response.

---

## 7. Security properties verified (Stages 1–2)

Stage 1:

- AI disabled by default; no source-egress endpoint exists.
- Status and consent endpoints perform no outbound requests.
- API key has `repr=False` and is never included in status/consent/error payloads.
- Provider base URL is validated but never returned.
- `mock` is rejected in production by configuration and by the provider factory.
- Remote providers cannot use plain `http`; URL credentials are rejected.
- Consent is repository-scoped, fingerprint-bound and revocable.
- Repository deletion removes consent.
- Configuration errors expose stable codes, not raw values.

Stage 2:

- Only the validated startup configuration can construct a provider.
- Provider requests use a normalized model/messages/token/temperature contract; raw provider
  payloads never reach the application layer.
- The transport disables environment proxies and rejects all redirects.
- TLS verification uses the system default and is never disabled.
- Only `http`/`https` URLs are accepted; URL credentials are rejected.
- Successful responses require `application/json`; bodies are capped at 1 MiB by default.
- Provider errors use fixed messages and never include API keys, URLs, request bodies or raw provider
  responses.
- Provider transport logs nothing; no prompt, source or response content is logged.
- One provider request may run at a time per process; no background worker exists.
- No `/ask` or source-transmission endpoint exists, so Stage 2 cannot transmit repository code.

---

## 8. Stage 2 — Provider abstraction and secure transport

### Files created

| File | Purpose |
| --- | --- |
| `apps/api/app/ai/providers/base.py` | Normalized request/response, provider info, usage, normalized errors |
| `apps/api/app/ai/providers/mock.py` | Deterministic, network-free mock provider and configurable replies |
| `apps/api/app/ai/providers/openai_compat.py` | OpenAI-compatible chat-completions adapter |
| `apps/api/app/ai/providers/transport.py` | Hardened standard-library HTTP transport |
| `apps/api/app/ai/providers/__init__.py` | Provider factory and public exports |
| `apps/api/tests/test_ai_provider.py` | Provider/factory/error/retry tests |
| `apps/api/tests/test_ai_transport.py` | Transport security tests with a loopback server |

### Normalized interface

`CompletionRequest` carries only:

- model;
- an ordered tuple of `system`/`user`/`assistant` messages;
- `max_output_tokens`;
- `temperature`.

`single_turn()` provides the common system-instructions + user-content form. Validation rejects
empty models/content, missing user messages, unsupported roles, invalid token/temperature ranges and
oversized aggregate messages.

`CompletionResponse` carries:

- response text;
- normalized `ProviderInfo(name, model, local)`;
- optional `TokenUsage(prompt_tokens, completion_tokens, total_tokens)`;
- optional finish reason.

No arbitrary provider-specific fields, raw JSON or raw headers are exposed.

### Mock provider

- Deterministic default response: `"Mock response."`.
- Queue of `MockReply` values for configurable test responses.
- Simulates timeout, rate limit, authentication failure, unavailable, invalid response and request
  rejection through normalized `ProviderError` codes.
- Records calls for assertions; never opens a socket.
- Production protection is bound to the trusted `AIConfig.environment` (derived from application
  `Settings`). The factory has no caller-supplied environment argument and rejects mock whenever
  `AIConfig.is_production` is true, even if a test forces `configured=True`.

### OpenAI-compatible adapter

- `POST {base_url}/chat/completions`, adding `/chat/completions` unless already present.
- Sends `model`, normalized `messages`, `max_tokens`, `temperature`, `stream: false`.
- Adds `Authorization: Bearer …` only when an API key is configured.
- Local OpenAI-compatible endpoints (including Ollama `/v1`) work without a key.
- Request model must match the Stage 1 configured model.
- Request output tokens must not exceed Stage 1 `max_output_tokens`.
- Request temperature must match the validated startup policy; a request cannot silently override it.
- Parses `choices[0].message.content`, optional `finish_reason` and optional usage metadata.
- Rejects invalid JSON, missing choices/message/content, non-string content and invalid usage.
- No provider-specific features beyond common chat completions.

### Secure transport

- Standard-library `urllib.request` only.
- Explicit timeout from Stage 1 configuration.
- `ssl.create_default_context()` with hostname checking and certificate verification; insecure custom
  contexts are rejected.
- Explicit empty `ProxyHandler`; environment proxies are not inherited.
- Custom redirect handler rejects every 3xx response, including cross-host redirects.
- `http`/`https` only; URL credentials, query strings and fragments rejected.
- Response bodies are read with a hard byte cap (`1 MiB` default) and successful responses must be
  `application/json`.
- `max_response_bytes` and aggregate response-header bytes (`64 KiB` default) must be positive.
- `HTTPError` bodies and headers are bounded by the same caps.
- `http.client.HTTPException` families (`IncompleteRead`, `BadStatusLine`, framing failures) are
  converted to fixed `TransportError` messages with no partial response bytes.
- Header names/values reject CRLF injection.
- HTTP errors are returned as bounded status/headers/body to the adapter; bodies are never surfaced
  to clients.
- Tests use a loopback-only HTTP server and a fake transport; no external network is contacted.

### Errors and retries

Normalized codes:

```
provider_timeout
provider_rate_limited
provider_authentication_failed
provider_unavailable
provider_invalid_response
provider_request_rejected
provider_configuration_error
```

Retry policy:

- retry **only** HTTP 429 with a finite, non-negative numeric `Retry-After` or a valid future
  HTTP-date ≤ 2 seconds;
- reject NaN, ±infinity, negative values and malformed dates;
- at most `REPO_ATLAS_AI_MAX_RETRIES` (0–2);
- injectable sleep function for tests;
- never retry authentication, validation, timeout, network or 5xx failures, because the request may
  already have been processed;
- local concurrency rejection uses `provider_rate_limited` with no upstream call.

---

## 9. Tests

### New Stage 1 tests

```
tests/test_ai_config.py  13 passed
tests/test_ai_api.py     14 passed
```

### New Stage 2 tests

```
tests/test_ai_provider.py  34 passed
tests/test_ai_transport.py 22 passed
tests/test_ai_boundary.py   3 passed
```

Stage 2 coverage includes:

- protocol and message validation, including invalid message objects and malformed types;
- mock provider determinism, queued replies, simulated timeout/rate/error/malformed response;
- factory rejection for disabled/misconfigured/production-mock, including trusted environment;
- OpenAI request URL/headers/body/token/temperature/timeout formatting;
- usage/finish-reason parsing and missing usage;
- missing/invalid model and response bodies;
- 401/403, 400/422, 429 and 5xx mapping;
- bounded retry, Retry-After numeric/date validation, NaN/infinity/negative rejection,
  Retry-After cap, no-retry for auth/timeout/network/5xx, retry limit zero and two;
- concurrency guard, shared default semaphore, release after timeout and unexpected exceptions;
- API key redaction and invalid-key configuration;
- loopback redirect rejection for 301/302/303/307/308, same-host and cross-host;
- proxy isolation, TLS verification and insecure-context rejection;
- invalid scheme/credentials/header injection;
- invalid content type, oversized normal response and oversized HTTPError response;
- `HTTPException`/`IncompleteRead`/`BadStatusLine` normalization;
- API boundary: no `/ask` routes exist.

### Full regression

```
280 backend tests passed
55 frontend tests passed
ESLint / TypeScript clean
next build: 9 static routes, success
```

Existing Phase 1–5.2 suites remain unchanged and green.

---

## 10. Limitations at the end of Stage 2

These describe the state at the Stage 2 checkpoint; Phase 6 addressed items 1–3 and 6.

1. There was no `/ai/ask`, `/ai/preview`, prompt builder, grounding bundle or citation validator.
2. No source-code transmission workflow existed; the provider layer was not connected to an endpoint.
3. There was no assistant frontend; `/assistant` was a placeholder.
4. Conversation persistence, non-code document indexing and streaming remain deferred.
5. Retries are intentionally limited to rate-limit responses with a valid finite `Retry-After`;
   timeouts, network failures and 5xx are not retried.
6. Provider context-window limits were not enforced at this checkpoint; Phase 6 uses
   `max_context_tokens` when building and validating prompts.
7. Consent metadata is stored in local SQLite; it contains no key or source.
8. Status intentionally exposes provider/model names for the consent UI, but never keys or endpoints.
9. Body reads are capped at 1 MiB and aggregate response headers at 64 KiB; the standard library
   still sets the outer parser limit (roughly 100 headers / 64 KiB per line).
10. Concurrency is one provider call per process. Multiple worker processes would each have their own
    semaphore; the current app runs one Uvicorn worker by default.

---

## 11. Next stage

Stages 3–7 were delivered as **Phase 6**; see
[PHASE-6-IMPLEMENTATION.md](PHASE-6-IMPLEMENTATION.md). The grounding bundle, prompt builder,
`/ai/preview`, `/ai/ask`, citation validation and assistant UI all remain behind the consent, preview
and final secret gates described here.

