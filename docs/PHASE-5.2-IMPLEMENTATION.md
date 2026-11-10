# Phase 5.2 — Context Building and Evidence Validation

**Date:** 10 November 2026
**Result:** complete — deterministic evidence selection, deduplication, budgeted context assembly and
full-file hash validation. No LLM, provider, embedding, vector database or network call was added.
**Supersedes:** none. Phase 5.1 search/evidence endpoints remain unchanged; the Phase 2 explorer
contract is untouched.

---

## 1. Audit performed before coding

| Area | Finding | Decision |
| --- | --- | --- |
| Search service | `app/services/search.py` already ranks filename/path/symbol/code hits and exposes repository-scoped queries | Reuse its internal hits for candidate generation; no second search path |
| Chunk model | `code_chunks` stores text, spans and a per-window `chunk_hash` | Keep; `chunk_hash` is **not** a file hash |
| File hash | `files.content_hash` exists in migration 0001 but was never populated | Populate it with the full-file SHA-256; **no migration** |
| Symbol index | `symbols.kind` has a closed vocabulary with exact AST spans | Use the real kinds as evidence types; do not invent new ones |
| Evidence API | Phase 5.1 `read_source_range` validates paths and returns current lines | Reuse the resolver/security rules; add a per-request snapshot cache |
| Index generation | `repos.index_generation` increments after a completed scan | Stamp every evidence item and support an optional expected-generation guard |
| Graph | NetworkX degrees are available but expensive for per-request context | Use a bounded resolved-edge count only as a small, explainable ranking bonus |
| Risks | Stale chunks, same-size/same-mtime edits, overlapping chunks, secret files, unbounded context, provider leakage | Addressed below |

---

## 2. Files

### Created

| File | Purpose |
| --- | --- |
| `apps/api/app/services/evidence.py` | Evidence model, secure source snapshots, hash/range/secret validation |
| `apps/api/app/services/context.py` | Candidate recall, ranking, deduplication, budget packing, response assembly |
| `apps/api/app/api/v1/context.py` | `POST /repos/{repo_id}/context` and schemas |
| `apps/api/tests/test_context_api.py` | 21 context/evidence tests |
| `docs/PHASE-5.2-IMPLEMENTATION.md` | This record |

### Modified

| File | Change |
| --- | --- |
| `apps/api/app/indexer/chunks.py` | `hash_source(source)` full-file SHA-256 helper |
| `apps/api/app/indexer/intelligence.py` | Write `files.content_hash` during parsing, including parse-error paths |
| `apps/api/app/services/search.py` | Expose `query_tokens`, `collect_search_hits`; carry `content_hash`, `chunk_id`, `chunk_hash` in hits |
| `apps/api/app/api/router.py` | Register the context router |
| `README.md`, `docs/ARCHITECTURE.md`, `docs/DATABASE.md`, `docs/SECURITY.md`, `docs/DEVELOPMENT_PLAN.md` | Documentation |

No frontend code changed.

---

## 3. Database changes

**No migration.** The pre-existing nullable `files.content_hash` column is now populated with the
SHA-256 of the raw indexed bytes for every parsed file. It remains `NULL` for unreadable or
unparsed files.

- Parsing already has the exact source bytes in memory, so hashing adds one pass without a second
  file read.
- `files.content_hash` is indexed by `idx_files_hash`.
- `code_chunks.chunk_hash` remains a per-window hash and is not used for freshness.
- Existing databases built before 5.2 have `content_hash = NULL`; context reports that evidence as
  `stale` (`missing_indexed_content_hash`) until the repository is rescanned.

---

## 4. Evidence model

Each selected evidence item contains:

```
id, repo_id, file_id, path, name, language,
evidence_type, symbol_name, symbol_qualname,
start_line, end_line, merged_chunks,
snippet, character_count, estimated_tokens,
truncated, truncation_reason,
retrieval_method,
ranking { score, reason, components, matched_terms, query_term_count },
validation { status, reason, index_generation },
freshness { status, indexed_content_hash, current_content_hash, size_bytes, mtime_ns },
content_hash, index_generation
```

**Evidence types** come from real data only:

- AST kinds: `function`, `method`, `class`, `interface`, `type_alias`, `enum`, `variable`,
  `module`, `decorator`.
- `code_chunk` for FTS5 chunk hits.
- `file_metadata` for filename/path hits.

No import/dependency *items* are fabricated. Resolved dependency counts are used only as a ranking
signal; dependency details remain in the graph API.

Stable IDs: `ev:sym:<symbol_id>`, `ev:chunk:<chunk_id>`, `ev:file:<file_id>:<match_type>`, and
`ev:file:<file_id>:<start>:<end>:code_chunk` for merged chunks. They are stable while the index
generation is unchanged.

---

## 5. Ranking strategy

```
score = 0.50 × base search score
      + 0.30 × query-term coverage
      + 0.15 × evidence-type priority
      + exact-match bonus
      + dependency bonus
```

| Component | Value / meaning |
| --- | --- |
| Base score | Phase 5.1 score: filename/path/symbol tiers or `1/(1+|bm25|)` |
| Query coverage | matched question terms / total terms, substring match on the candidate text/path |
| Type priority | symbols 1.0, variables/modules 0.9, code chunks 0.78, file metadata 0.45 |
| Exact bonus | exact symbol name `+0.08`, exact filename `+0.08`, exact path `+0.04` |
| Dependency bonus | `+0.02` when the file participates in resolved dependency edges |

Ties break on type priority, path, start line and stable ID. Every item carries a human-readable
reason listing the components and matched terms. Scores are ranking values, **not confidence
percentages**, and no semantic understanding is claimed.

For natural-language questions, context recall queries the full question plus each distinct term
(up to eight) through the same Phase 5.1 search functions, then merges by result ID. Common question
words (for example `how`, `is`, `the`) are removed before expansion and coverage scoring. Ranking
still measures coverage of the original code-bearing terms; `search.expanded_terms` and
`subquery_count` expose the expansion.

---

## 6. Deduplication

- **Identical snippets:** code chunks with the same text in the same file keep only the
  highest-ranked item (`duplicate_snippet`).
- **Same symbol:** duplicate symbol IDs are dropped (`duplicate_symbol`).
- **Overlapping/adjacent chunks:** chunks from the same file are merged when ranges overlap or touch
  and the combined span fits `max_lines_per_item`. The representative is the highest-scored member;
  the range is the union, so line numbers stay accurate. Merged-away items are listed with
  `merged_overlapping_chunk`.
- **Distinct symbols:** symbol ranges are never merged or discarded for overlapping each other. A
  class and its method can both be selected.
- **Chunk vs symbol:** a code chunk that overlaps a retained symbol is dropped as `overlaps_symbol`;
  symbol evidence is authoritative for that region.
- **File metadata:** dropped when the same file already has symbol/code evidence
  (`file_metadata_superseded`).
- Chunks from different files are never combined, even with identical text.

---

## 7. Context builder

Budget defaults (8 GB development target):

| Limit | Default | Hard cap |
| --- | --- | --- |
| Items | 12 | 50 |
| Characters | 24,000 | 200,000 |
| Estimated tokens | 6,000 | 50,000 |
| Source lines per item | 80 | 500 |

- Token estimate is deterministic: `ceil(characters / 4)`. No tokenizer model is loaded.
- Candidates: at most 120 hits fetched, 60 ranked candidates validated after deduplication.
- Each selected item may be clipped to the remaining character/token budget at a line boundary;
  `truncated` and `truncation_reason` are set and a warning is emitted.
- Items that do not fit, or arrive after `max_items`, are returned in `excluded_evidence` with
  `item_budget`, `character_budget`, `token_budget` or `candidate_limit`.
- `completeness`: `complete`, `partial`, `insufficient` or `empty`.
- `validation_summary` counts every candidate that reached validation (including valid items later
  excluded by the budget), not only the selected items.
- Warnings cover stale/missing/secret exclusions, budget clipping, candidate limits and a concurrent
  generation change.

---

## 8. Content freshness and validation

- Parsing writes `sha256(raw_bytes)` to `files.content_hash`.
- A context request reads each unique candidate file once (≤ 1 MiB), decodes it, and computes the
  same hash. No repeated hashing within the request.
- Validation order: generation guard → path resolution → file existence → read/size/binary →
  secret pattern → full-file hash → line range.
- Statuses: `valid`, `stale`, `missing`, `inaccessible`, `rejected_secret`, `invalid_range`.
- Stale reasons include `content_hash_mismatch`, `missing_indexed_content_hash` and
  `index_generation_mismatch`.
- Deleted files are `missing`; permission/size/binary failures are `inaccessible`; ranges past the
  end are `invalid_range`.
- A failed validation is **never** turned into valid evidence. Snippets are always taken from the
  validated current text, never from an unchecked stored chunk.
- No automatic re-index is triggered; warnings tell the caller to rescan.

---

## 9. API

`POST /api/v1/repos/{repo_id}/context`

```json
{
  "question": "how is the graph cache invalidated?",
  "search_type": "all",
  "language": "python",
  "directory": "apps/api",
  "context_budget": {
    "max_items": 12,
    "max_characters": 24000,
    "max_estimated_tokens": 6000,
    "max_lines_per_item": 80
  },
  "expected_generation": 4
}
```

Response includes `question`, `generation`, `search` metadata, effective `budget`,
`selected_evidence`, `excluded_evidence`, counts, character/token totals, `completeness`,
`validation_summary` and `warnings`.

Validation errors follow existing conventions: 400 empty/whitespace question, 404 unknown repository,
422 schema/range errors.

---

## 10. Security

- Entirely local; no provider SDK, network call, telemetry or upload.
- Read-only source access through the Phase 5.1 resolver; traversal and symlink/junction escapes are
  rejected.
- Strict repository scoping in every candidate query; cross-repository requests return nothing.
- Parameterised SQL and Phase 5.1's token-safe FTS builder are reused.
- Secret files are excluded at scan time; the current file text is re-checked before evidence is
  accepted, so a file that becomes secret-shaped after indexing is rejected.
- Responses contain relative paths only; internal exceptions are mapped to the standard error
  envelope.
- Bounded reads, hashes, candidates and output.

---

## 11. Verification

| Check | Result |
| --- | --- |
| Backend tests | **194 passed** (173 pre-existing + 21 new) |
| Frontend tests | **55 passed** (11 files) |
| ESLint / TypeScript | clean |
| Production build | 9 static routes, success |
| Real repository | 181 stored files, 144 parsed, 2,145 chunks, 144 files hashed |
| Symbol context | **204 ms**, 12 items, 5,392 chars |
| Code context | **103 ms**, 11 items, 5,404 chars |
| Natural-language context (8 items) | **179 ms**, 88 candidates, 80 excluded with reasons |
| Rescan with hashing | **2.7–5.1 s** |

Tests cover evidence construction, deterministic ranking, exact symbol/filename ranking, duplicate
snippets, overlapping chunk merging, distinct symbol preservation, item/character/token/line budgets,
same-size/same-mtime edits, deleted files, inaccessible files, secrets after indexing, invalid ranges,
cross-repository isolation, index-generation mismatch, empty/insufficient contexts and
provider-independent operation with network primitives patched to fail.

---

## 12. Known limitations

1. **Full-file reads for hashing.** A broad question can read up to 60 files of 1 MiB each. Candidate
   and budget caps bound it, but it is heavier than line-only reads.
2. **Old indexes need a rescan.** Files indexed before 5.2 have no `content_hash` and are reported
   stale until re-indexed.
3. **Token estimates are heuristic** (`ceil(chars/4)`), not provider-tokenizer exact.
4. **Recall expansion is lexical.** Per-term queries improve natural-language recall but never infer
   synonyms or semantics.
5. **Ranking is lexical and structural.** Import/dependency data contributes only a small bonus; no
   call-graph or semantic relevance is claimed.
6. **Symbol overlap is preserved by design.** Distinct symbols may repeat lines; chunks overlapping
   symbols are dropped.
7. **Chunk merge is conservative.** Only overlapping/adjacent chunks within one file and within the
   line limit are merged; no cross-file merging.
8. **Secret detection remains pattern-based.** A file matching a pattern is excluded wholesale.
9. **Excluded evidence is bounded by fetched candidates** (120 hits / 60 ranked); later hits are not
   listed individually.
10. **Generation changes during a request** are detected before the response is built; all selected
    evidence is rejected as `stale` (`index_generation_changed`) and the caller must retry. There is
    still a tiny window between the final generation read and the HTTP response.
11. **No persistence of context packs.** They are deterministic views, rebuilt per request.

---

## 13. Recommended commit message

```
feat(context): add validated evidence and context building (Phase 5.2)

- add a structured evidence model with deterministic, explainable ranking
- deduplicate identical snippets, merge overlapping/adjacent code chunks and
  preserve distinct AST symbols
- add a budgeted context builder returning selected and excluded evidence,
  completeness, token/character counts and warnings
- store full-file SHA-256 in files.content_hash during parsing and revalidate
  every candidate file once per request, rejecting stale, missing, inaccessible,
  secret-shaped and invalid-range evidence
- add POST /repos/{id}/context with validated schemas and an optional
  expected-generation guard
- verify with 194 backend tests, 55 frontend tests, lint, type-check and build
```
