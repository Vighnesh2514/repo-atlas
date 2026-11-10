# Phase 4 — Implementation Record

**Date:** 10 November 2026
**Result:** complete — SQLite intelligence is exposed as a bounded NetworkX graph and an interactive
React Flow architecture map, with filters, search, node/edge details, neighborhoods and statistics.
**Supersedes:** none. Phase 0–3 decisions are preserved except where noted in §8.

---

## 1. What was built

### Backend

| File | Purpose |
| --- | --- |
| `app/analysis/graph.py` | NetworkX graph construction, degrees, components, filtering, limits, neighborhood, node details, statistics |
| `app/analysis/graph_cache.py` | Bounded cache keyed by `(database, repo_id, index_generation)` |
| `app/api/v1/graph.py` | Graph endpoints and response schemas |
| `app/services/repos.py` | Cache invalidation on repository deletion |

### Frontend

| File | Purpose |
| --- | --- |
| `lib/api/graph.ts` | Typed, validated graph client |
| `lib/graph/layout.ts` | Deterministic layered layout with row wrapping |
| `components/architecture/architecture-view.tsx` | Canvas, toolbar, filters, search, zoom/fit/reset, side panel |
| `components/architecture/file-node.tsx` | File node card with language, symbols, in/out degrees, unresolved badge |
| `components/architecture/graph-details.tsx` | Node/edge inspector, imported/importing lists, non-drawn imports, Code Explorer link |
| `components/architecture/graph-stats.tsx` | Repository graph statistics and top lists |
| `app/architecture/page.tsx` | Replaced the Phase 1 placeholder with the real map |

### Tests

`tests/test_graph_api.py` (12), `tests/architecture.test.tsx` (11), `tests/graph-layout.test.ts` (7),
plus `tests/react-flow-mock.tsx` for the canvas primitives.

**No database migration was required.** The graph is computed from `files`, `edges` and `symbols`.

---

## 2. Graph data model

Nodes are repository files:

```
id, name, path, dir_path, extension, language, symbol_count, import_count,
parse_status, size_bytes,
external_imports, unresolved_imports, ambiguous_imports,
in_degree, out_degree, is_isolated
```

Edges are **aggregated resolved local imports** (one edge per ordered file pair):

```
id ("e:<source>:<target>"), source, target, source_path, target_path,
import_count, verified_count, confidence, status ("resolved"),
imports: [{ module, imported_name, alias, import_type, kind, is_type_only,
            line, status, confidence, resolution, reason }]
```

Only `status='resolved'` edges with a target file become connections. External, unresolved and
ambiguous declarations remain in node counters, `non_resolved` detail lists, and repository
statistics — they are never drawn and never guessed into a target.

---

## 3. NetworkX implementation

- SQLite is the source of truth; the graph is a **computed view**. Nothing is written back.
- Construction: one query for nodes, one for import/re-export edges; edges are grouped by
  `(src_file_id, dst_file_id)` and stored as a `networkx.DiGraph`.
- Degrees use `graph.in_degree`/`out_degree` (distinct files, not declarations).
- Isolated files: `degree == 0`.
- Components: `nx.weakly_connected_components` with largest-component size.
- Neighborhoods: BFS with `nx.single_source_shortest_path_length` (directed for inbound/outbound,
  undirected view for "both"), capped by distance, degree and path order.
- Statistics: top inbound/outbound (degree), language/directory histograms, status totals.
- **Caching:** one immutable graph per `(database file, repo id, generation)`. A completed scan bumps
  `index_generation`, so the next request rebuilds; deletion invalidates explicitly. Cache size is 1
  graph to respect the 8 GB memory budget. A rebuild is ~450 ms for this repository.

---

## 4. API (all under `/api/v1`)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/repos/{id}/graph` | Overview nodes/edges + statistics + limit metadata. Params: `directory`, `language`, `ext`, `q`, `include_isolated`, `max_nodes`, `max_edges` |
| GET | `/repos/{id}/graph/statistics` | NetworkX-derived statistics |
| GET | `/repos/{id}/graph/nodes` | Paged nodes (`limit` 1–200, `offset`) + filters |
| GET | `/repos/{id}/graph/edges` | Paged resolved edges; filters apply to both endpoints |
| GET | `/repos/{id}/graph/search?q=` | Name/path search, ranked, limit 1–50 |
| GET | `/repos/{id}/graph/nodes/{file_id}` | Node + incoming/outgoing relationships + non-resolved declarations |
| GET | `/repos/{id}/graph/neighborhood` | `file_id`, `depth` 1–5, `direction=both\|inbound\|outbound`, caps |

Responses expose **repository-relative paths only**. Invalid directories (`..`, absolute) return 400;
unknown repositories/nodes return 404; invalid limits/directions return 422. All identifiers are
stable: numeric file IDs and `e:<source>:<target>` edge IDs.

---

## 5. Graph limits

| Scope | Default | Hard request cap | Env var |
| --- | --- | --- | --- |
| Overview nodes | 150 | 500 | `REPO_ATLAS_GRAPH_MAX_NODES` |
| Overview edges | 300 | 1,000 | `REPO_ATLAS_GRAPH_MAX_EDGES` |
| Neighborhood nodes | 50 | 200 | `REPO_ATLAS_GRAPH_NEIGHBORHOOD_NODES` |
| Neighborhood edges | 100 | 500 | `REPO_ATLAS_GRAPH_NEIGHBORHOOD_EDGES` |

Overview truncation is deterministic: nodes are ordered by full-graph degree and then path; edges by
declaration count and endpoint paths. The response always includes `meta.total_nodes`,
`meta.total_edges`, `returned_*`, `omitted_*`, `limited`, the effective limits and a human-readable
`suggestion`. The UI shows a "Graph limited" banner; nothing is truncated silently.

---

## 6. Layout and UI

- **Layout:** layered top-down. Roots (no incoming imports) start at the top; each dependency is one
  row below its longest importing path. Cyclic nodes are grouped in one deterministic extra row.
  Layers wider than 10 nodes wrap into additional rows to keep the aspect ratio usable. Isolated files
  sit in the first layer.
- **Initial view:** if fitting the whole graph would drop below 28% zoom, the view opens centered on
  the most connected file at 55% zoom. **Fit view** always shows the entire current graph.
- **Controls:** zoom in/out, fit, reset, repository selector, language filter, folder filter, node
  search, and an "Unresolved info" toggle that reveals non-drawn import counts on nodes.
- **Node cards:** file name, folder, language, symbol count, in/out dependency counts, isolated and
  parse-status markers, and an unresolved badge when enabled.
- **Edges:** smooth-step, directional arrow markers, solid for verified and dashed for estimated
  confidence, aggregated count label when >1.
- **Details panel:** file metadata, "Open in Code Explorer" link, imported/importing file lists,
  expand-neighborhood action, and collapsible external/unresolved declarations. Edge selection shows
  every import declaration with line, type, confidence, resolution and reason.
- **Statistics panel:** files, resolved pairs/declarations, isolated files, components, external/
  unresolved/ambiguous counts, top inbound/outbound files, and language distribution, explicitly
  labelled **Static analysis**.

---

## 7. Verified results

| Check | Result |
| --- | --- |
| Backend tests | ✅ **149 passed** in 23.2 s |
| Frontend tests | ✅ **55 passed** (11 files) |
| Lint / type-check | ✅ clean |
| Production build | ✅ 9 routes |
| Real repository | 170 files, 275 resolved file pairs, 405 resolved declarations, 56 isolated, 59 components, 382 external, 12 unresolved, 0 ambiguous |
| Overview | 150 nodes / 275 edges, `limited=true` (20 files omitted), banner rendered |
| Graph API | first build ~0.45–1.7 s depending on load; cached overview **22–36 ms** (236 KB payload); neighborhood ~60 ms; statistics ~42 ms |
| Browser | 150 nodes + 275 edges rendered, node details, edge declarations, filters, search, unresolved toggle, limit banner, zoom/fit/reset — **0 console errors** |
| Memory | Uvicorn ~19 MB (idle, graph cached); Next production server measured previously ~78 MB |

The repository's intentionally broken Phase 3 fixture continues to produce one partial parse, which
does not block graph construction.

---

## 8. Bugs found and fixed during verification

1. **Cache collisions across databases.** The first cache key was `(repo_id, generation)`; tests with
   separate temp databases reused id 1/generation 1 and served another repository's graph. Key now
   includes the SQLite file path, and deletion invalidates entries.
2. **Empty-string JSON key.** `statistics.directories` used `""` for the repository root, which
   PowerShell's JSON parser rejects. Root is now `"."`, and `directory=.` filters to root-level files.
3. **React Flow nodes unmeasured → no edges.** Nodes rendered with `visibility: hidden` and edge
   positions were never computed. Explicit node dimensions, measured sizes and handle bounds fixed
   rendering of all 275 edges.
4. **Zoom/fit silently no-op with `duration`.** React Flow 12.12.1 ignored animated viewport calls in
   this setup. Calls no longer pass a duration, and Fit is computed explicitly from layout bounds.
5. **Unreadable 5% fit.** Wide layers produced a 15,000 px graph. Layers now wrap at 10 nodes and the
   initial view focuses the most connected file at 55% zoom; Fit still shows everything.

---

## 9. Deviations and known limitations

1. **Edges are aggregated per file pair**, with per-declaration detail nested. This keeps React Flow
   readable; per-declaration graph edges would multiply node connections.
2. **External/unresolved/ambiguous imports are not drawn.** They are available as node counts, detail
   lists and statistics. There are no synthetic package nodes in the MVP.
3. **The graph is import relationships, not a call graph.** The UI states this explicitly.
4. **Overview truncation prioritises high-degree files.** The meta block reports omitted counts and
   suggests filters; it never silently drops data.
5. **Cycle layout is not SCC-aware.** Cyclic nodes are grouped in one row; edge direction remains
   accurate but the layout is not a full Sugiyama implementation.
6. **Fixed node dimensions.** Variable-height cards would require measured-layout support; the design
   uses a constant size for deterministic fit.
7. **Cache holds one graph.** Switching repositories or rescanning rebuilds; this is intentional for
   the 8 GB target.
8. **Large-repository performance is untested beyond ~170 files.** The overview is bounded, but the
   one-time graph build scales with all file/edge rows.
9. **Pagination endpoints are independent**; nodes/edges pages do not guarantee matching endpoints in
   the same page. Consumers should use the overview or filters for coherent subgraphs.
10. **No graph persistence or background graph warmup.** The first request after indexing pays the
    build cost.
11. **Statistics top lists are capped at 10** and directories at 200 entries.
12. **No authentication**; loopback-only as before. Graph responses contain repository-relative paths
    only, never absolute filesystem paths.
