# Phase 7 — Advanced Code Intelligence: Transitive Impact Analysis

**Status:** complete (27 November 2026)
**Prerequisite:** Phases 1–6 at `7d7b07c`
**Feature:** reverse dependency and bounded transitive impact analysis

Phase 7 answers “what could be affected if I change this file or symbol?” using the existing
resolved local import graph, existing AST symbols and existing generation-keyed graph cache. It does
not create a second graph, execute code, inspect runtime traces or add a database migration.

---

## 1. Product behavior

- Select a repository and a file, or open an impact link from the Architecture Map or Code Explorer.
- Optionally select an AST symbol from the file.
- Traverse reverse dependencies up to a configured depth.
- Inspect:
  - direct dependents;
  - indirect dependents with depth and shortest dependency chain;
  - dependency direction and import declarations;
  - explainable per-file impact scores;
  - symbol-name import matches, with an explicit ambiguity indicator for duplicate names;
  - possible test files;
  - partial-result labels separating returned counts from discovered totals;
  - cycle groups and truncation metadata;
  - an interactive subgraph with propagation vs contextual edge roles.
- Open any affected file in the existing Code Explorer at its exact path.

The UI states clearly that static imports are not runtime calls and that test candidates are not
coverage proof. It also reports when a symbol name is ambiguous and when a displayed report no longer
matches the repository generation.

---

## 2. Backend architecture

### New modules

| File | Responsibility |
| --- | --- |
| `app/analysis/impact.py` | Reverse BFS, cycle detection, symbol-name matching, test heuristics, scoring, bounded payload |
| `app/api/v1/impact.py` | FastAPI query validation and response schemas |
| `apps/web/lib/api/impact.ts` | Runtime-validated impact client |
| `apps/web/components/impact/*` | Impact controls, subgraph, report lists and node details |
| `apps/web/app/impact/page.tsx` | `/impact` route |

The router registers `impact.router`; `app/analysis/impact.py` reuses:

- `RepositoryGraph` and `edge_payload`/`node_payload` from `app/analysis/graph.py`;
- `get_repository_graph()` from `app/analysis/graph_cache.py`;
- `symbols` and resolved `edges` already written by the Phase 3 indexer;
- existing path validation and `AppError` conventions.

No new runtime dependency was added. NetworkX and React Flow were already present.

### Traversal

1. Resolve the requested repository-relative `path` against `RepositoryGraph.nodes`.
2. If `symbol_id` is supplied, validate that it belongs to the selected file and repository.
3. Reverse the in-memory graph and run breadth-first search from the selected node.
4. Sort neighbours by path and ID before visiting, producing deterministic output.
5. Track a visited/depth map so cycles terminate and each file appears once.
6. Stop at `depth`, `max_nodes` or `max_edges`; report truncation.
7. Detect cycles with strongly connected components on the bounded selected subgraph.
8. Build direct/indirect lists from BFS depth, then score and sort deterministically.

The graph cache is keyed by `(database, repo_id, index_generation)`, so a completed re-index invalidates
the old graph automatically.

---

## 3. API

```text
GET /api/v1/repos/{repo_id}/impact
  ?path=<repository-relative path>
  &symbol_id=<optional AST symbol id>
  &depth=5                 # 1..10
  &max_nodes=200           # 1..500
  &max_edges=600           # 1..1000
```

Response highlights:

```json
{
  "repo_id": 1,
  "generation": 3,
  "path": "src/core.py",
  "seed": { "...": "graph node plus depth=0, relationship=selected_file" },
  "symbols": [ { "id": 10, "name": "calculate", "kind": "function" } ],
  "selected_symbol": null,
  "selected_symbol_ambiguous": false,
  "selected_symbol_duplicate_count": 0,
  "summary": {
    "direct_count": 2,
    "indirect_count": 4,
    "affected_count": 6,
    "affected_total": 6,
    "direct_available": 2,
    "test_count": 2,
    "ambiguous_symbol_match_count": 0,
    "max_depth_reached": 3,
    "cycle_detected": false,
    "truncated": false,
    "partial": false,
    "ranking_note": "Scores order affected files by explainable dependency signals; they are not probabilities."
  },
  "direct_dependents": [],
  "indirect_dependents": [],
  "test_candidates": [],
  "nodes": [],
  "edges": [ { "impact_role": "propagation | context" } ],
  "cycle_groups": [],
  "limitations": [],
  "meta": {
    "returned_nodes": 7,
    "discovered_nodes": 7,
    "truncated_nodes": false,
    "discovery_truncated": false
  }
}
```

Every affected node includes:

- `depth`, `direct`, `relationship`, `dependency_chain`, `dependency_target`;
- `dependency_imports` and `imported_names`;
- `score`, `score_factors`, `symbol_match`, `symbol_match_ambiguous`, `symbol_match_reason`,
  `is_test`, `test_reasons`;
- `in_cycle`;
- all standard graph-node fields (`id`, `path`, language, degrees, parse status, counts).

`edges[].impact_role` is either `propagation` (the edge lies on a selected shortest dependency
chain) or `context` (another resolved dependency among displayed nodes).

Validation:

- unknown repository → `404 repository_not_found`;
- missing file → `404 impact_file_not_found`;
- symbol not in the selected file → `404 impact_symbol_not_found`;
- traversal/absolute path → `400 path_traversal` / `invalid_path`;
- bad depth or limits → `422`.

---

## 4. Symbol-level analysis

Only relationships supported by existing data are reported:

- The selected file’s AST symbols are listed.
- For a selected symbol, direct dependents are checked for an import declaration whose
  `imported_name` equals the symbol name (or its final qualified-name component).
- Such a dependent gets `symbol_match=true` and
  `relationship=direct_symbol_name_import` only when the selected symbol name is unique in the file.
- If multiple symbols in the selected file share that name, the response sets
  `selected_symbol_ambiguous=true`, reports the duplicate count, marks matching dependents with
  `symbol_match_ambiguous=true`, uses `relationship=direct_symbol_name_ambiguous`, and awards no
  unique-match score bonus.
- A dependent that imports the file but not that name remains a file-level relationship.
- Indirect dependents are never presented as symbol-specific.

This is an import-name match, **not** a call graph or type-resolution proof. The API and UI state this
limitation explicitly, including the ambiguity case.

---

## 5. Test impact discovery

A file is a potential test candidate when it is inside a test-like directory or matches a test
filename pattern, and it appears in the resolved reverse dependency closure.

Patterns include:

- directories: `test`, `tests`, `__tests__`, `spec`, `specs`, `e2e`, `testing`;
- Python: `test_*.py`, `*_test.py` (and `.pyi`);
- JavaScript/TypeScript: `*.test.*`, `*.spec.*`, `test.*`, `spec.*`.

Each candidate includes transparent `test_reasons`, such as direct import or depth. The UI and
documentation state that this is a heuristic and does not prove a test executes the changed code.

---

## 6. Impact scoring

Scores are deterministic ordering heuristics from 0–100, not probabilities. Factors include:

- direct dependent (+70) or indirect depth base;
- named import count;
- module-level import;
- verified vs estimated import resolution;
- import-name match with the selected symbol, only when the name is unambiguous;
- ambiguous symbol names add an explanatory zero-point factor;
- test path/filename heuristic;
- number of files that directly import the affected file.

Every score carries human-readable `score_factors`; the summary includes `ranking_note`. If the
uncapped factors exceed 100, the response adds an explicit `Score cap applied: N → 100` factor so the
displayed factors reconcile with the final bounded score.

Partial results are explicit: `affected_count` is the number of returned affected files,
`affected_total` is the number discovered within the discovery bound, `summary.partial`/`truncated`
show that the result is bounded, and `meta.discovered_nodes` distinguishes discovered from returned
graph nodes.

---

## 7. Frontend

`/impact` provides:

- repository selector, file search, selected-file display and optional symbol selector;
- depth control (1–5 in the UI; API accepts up to 10);
- Analyze file/symbol action;
- summary cards for affected (returned/discovered), direct, indirect, test and cycle counts;
- interactive React Flow subgraph using the existing `FileNode` and layered layout;
- node selection details with score factors, dependency chain and imports;
- propagation vs contextual edge styling and legend;
- direct and indirect dependency lists with source links;
- potential test candidates;
- generation status with manual check, stale warning and refresh action;
- limitations and cycle groups;
- loading, empty, error, truncated and no-dependents states.

The Architecture Map node details and Code Explorer header link into `/impact` with the selected
path, so the feature is part of the existing workflow rather than a separate application.

While a report is displayed, the UI checks the repository generation at a bounded interval and offers
a manual **Check for updates** action. If the generation changed, it shows a stale-data warning and a
**Refresh report** action; refresh failures fall back to the normal error state. Switching
repositories clears the old report and its generation state.

---

## 8. Security and performance

- Repository-scoped queries; no cross-repository graph access.
- Paths are validated as repository-relative; only indexed paths are accepted.
- Symbol IDs must belong to the selected file/repository.
- Responses contain relative paths only; no root or absolute filesystem path.
- Traversal is bounded by depth (≤10), returned nodes (≤500), returned edges (≤1000) and a discovery
  scan cap of 2,000 nodes; UI defaults are lower.
- BFS visited set terminates cycles; SCCs are computed only on the returned bounded subgraph.
- Partial results report both returned and discovered counts; omitted nodes are not analyzed.
- Reuses the generation-keyed graph cache; no duplicate graph or migration.
- No repository files are read for impact analysis.
- No network egress, AI provider call or shell/filesystem execution.
- Existing SQLite, NetworkX and React Flow infrastructure only; no Docker/Redis/PostgreSQL/vector DB.

---

## 9. Tests

Backend (`tests/test_impact_api.py`):

- direct and transitive dependents;
- depth and node limits, including returned vs discovered totals;
- large chain bounds and partial-result metadata;
- cyclic dependency termination and cycle groups;
- self-dependency handling with and without a real direct dependent;
- unresolved import exclusion;
- unique and ambiguous symbol-name matching, including no unique-match bonus for ambiguity;
- test candidate heuristics;
- deterministic ordering/scores;
- propagation vs contextual edge roles and multiple-path determinism;
- cross-repository isolation;
- generation change after re-index;
- score-cap explanation;
- missing file, traversal, invalid limits and missing repository.

Frontend (`tests/impact.test.tsx`):

- report rendering from a deep link;
- direct/indirect/test sections and score factors;
- graph node selection and dependency chain;
- file search and analyze action;
- symbol selection included in the request;
- ambiguous symbol labeling;
- generation matches, generation change, stale warning and successful refresh;
- stale-refresh failure and generation-check failure;
- repository switching clears the old report;
- empty, loading and error states.

Regression:

```text
Backend: 313 passed
Frontend: 75 passed across 13 files
Python compileall: passed
ESLint: passed
TypeScript: passed
Production build: passed
```

---

## 10. Known limitations

1. Static resolved imports only; external, unresolved and ambiguous declarations are excluded.
2. Imports are not runtime calls; transitive closure does not prove runtime impact or data flow.
3. Symbol impact is import-name matching, not a call graph, type binding or runtime resolution.
   Same-name symbols are reported as ambiguous, but the actual runtime binding is not known.
4. Test candidates are heuristics; coverage is not measured.
5. Traversal is bounded; returned counts and discovered totals are reported separately, but the
   discovery scan itself has a 2,000-node cap.
6. Cycle detection covers only the returned bounded subgraph.
7. Impact scores are ordering heuristics, not probabilities or measured risk. Scores are capped at
   100 and the cap is listed as a factor.
8. No export to Markdown/JSON yet.
9. No reverse-dependency data for non-code files beyond indexed parsed files.
10. Contextual edges are displayed for dependency context; only `impact_role=propagation` edges lie on
    a selected shortest dependency chain.
11. Stale reports are detected by periodic/manual generation checks. If the repository changes while
    the browser is inactive or closed, the warning appears when the check next runs.
