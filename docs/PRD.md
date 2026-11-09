# RepoAtlas — Product Requirements Document (PRD)

**Version:** 1.0 (MVP, Phase 0 baseline)
**Status:** Approved scope for MVP
**Owner:** Principal Architect

---

## 1. Problem

Joining an unfamiliar codebase is slow. Developers need to answer questions like:

- Where does this request actually enter the system?
- If I change this file, what breaks?
- What is this function responsible for, and who calls it?

Existing tools either (a) require uploading code to a cloud service, (b) produce a static, unreadable
diagram, or (c) rely on regex guesses that mislead. RepoAtlas answers these questions **locally**,
using **syntax-aware parsing**, and is explicit about what it knows versus what it is guessing.

## 2. Target user

A single developer on a laptop, working on a repository they did not write, who wants to understand
structure fast without surrendering source code to a third party.

## 3. Goals

| # | Goal | Success signal |
| --- | --- | --- |
| G1 | Import and browse a local repo | A repo opens in < 5 s for metadata; tree renders with no errors |
| G2 | Extract real structure | Functions, classes, imports and exports extracted from AST, not regex |
| G3 | Visualise architecture | Interactive dependency graph with click-to-inspect, search and filters |
| G4 | Grounded Q&A | Every AI answer cites file paths and line ranges that exist in the index |
| G5 | Honest impact analysis | Inbound dependents shown as **verified** or **estimated** |
| G6 | Stay local by default | Zero network egress unless the user configures a provider |

## 4. Non-goals (MVP)

- Hosting, accounts, sharing, team workspaces
- Remote/cloud repository cloning
- Code editing, refactoring, or PR generation
- Semantic embeddings / vector search
- Languages beyond JavaScript, TypeScript (incl. TSX), Python

## 5. Functional requirements

### A. Repository Explorer

| ID | Requirement | Priority |
| --- | --- | --- |
| A1 | Register a local repository by absolute path; validate it is a directory (Git optional; "Git repository" detected and labelled) | Must |
| A2 | Show a hierarchical folder/file tree, lazily loaded per directory | Must |
| A3 | Ignore `node_modules`, `.git`, `dist`, `build`, `.next`, `__pycache__`, `.venv`, `venv`, `target`, `vendor`, coverage and cache dirs | Must |
| A4 | Show file metadata: size, language, last modified, line count | Must |
| A5 | Open a source file with syntax highlighting and line numbers | Must |
| A6 | Search files by name/path (fuzzy) | Should |
| A7 | Show repository-level summary: file count, languages, symbol count | Should |

### B. Code Intelligence

| ID | Requirement | Priority |
| --- | --- | --- |
| B1 | Parse JS, TS, TSX, MJS, CJS, PY with Tree-sitter | Must |
| B2 | Extract functions/methods, classes, interfaces/type aliases (TS), Python modules | Must |
| B3 | Extract imports/exports with the raw module specifier | Must |
| B4 | Resolve import specifiers to repository files where statically possible | Must |
| B5 | Record symbol definitions with line/column ranges | Must |
| B6 | Extract *intra-file* call relationships and `extends`/`implements` between known symbols | Should |
| B7 | Extract *cross-file* call edges when the target resolves to exactly one indexed symbol | Could (MVP: best-effort, labelled estimated) |
| B8 | Incremental re-index: only re-parse files whose content hash changed | Must |

**Parsing rule:** no regex-only extraction for B2–B7. Regex may only be used for cheap pre-filtering,
never as the source of a reported fact.

### C. Visual Architecture

| ID | Requirement | Priority |
| --- | --- | --- |
| C1 | Render a node-link graph of files (nodes) and import edges | Must |
| C2 | Pan, zoom, drag; deterministic layout (see ADR-7) | Must |
| C3 | Click a node to open a detail panel: path, symbols, inbound/outbound edges | Must |
| C4 | Filter by language, edge type, and verified/estimated | Must |
| C5 | Search nodes by file name or symbol name; matching nodes are highlighted | Must |
| C6 | Focus mode: show a node with N hops of neighbours | Should |
| C7 | Visual distinction between verified and estimated edges | Must |
| C8 | Handle 1,000+ node graphs without freezing the UI | Must |

### D. AI Assistant

| ID | Requirement | Priority |
| --- | --- | --- |
| D1 | Ask a natural-language question about the indexed repository | Must |
| D2 | Retrieval is local (keyword + symbol + path signals over SQLite) | Must |
| D3 | Answer includes citations: file path and line range, with the snippet used | Must |
| D4 | Clicking a citation navigates to the file at that line | Must |
| D5 | If evidence is insufficient, say so instead of inventing | Must |
| D6 | AI is **disabled by default**; requires explicit provider configuration + consent | Must |
| D7 | Show exactly what context will be sent before the first request | Must |
| D8 | Support at least one OpenAI-compatible provider and one local provider (Ollama) | Should |

### E. Impact Analysis

| ID | Requirement | Priority |
| --- | --- | --- |
| E1 | Select a file or symbol; list all inbound dependents (direct) | Must |
| E2 | Show transitive dependents up to a configurable depth | Should |
| E3 | Classify each relationship as `verified` or `estimated` with a human-readable reason | Must |
| E4 | Highlight the impacted subgraph in the visualization | Should |
| E5 | Export the impact list as JSON/Markdown | Could |

### F. Definition of "verified" vs "estimated"

| Label | Meaning | Examples |
| --- | --- | --- |
| **verified** | The specifier statically resolves to a file that exists in the index, and was derived from the AST | `import x from "../lib/x"`, `from pkg.mod import y`, same-file symbol reference |
| **estimated** | Resolution required inference, heuristics, or name matching | tsconfig `paths`/`baseUrl`, barrel re-export chains, dynamic `import()`, Python dynamic imports, name-only symbol matches, unresolved packages assumed external |

Rules:
- An unresolved specifier maps to **no edge** (or an `external`/`unresolved` node), never a guessed edge.
- Estimated edges must carry a `reason` string surfaced in the UI.
- Aggregate counts always separate the two.

## 6. Non-functional requirements

| ID | Requirement |
| --- | --- |
| N1 | Localhost-only binding; no telemetry |
| N2 | Index a 2,000-file repo in < 60 s on this hardware; usable progress UI |
| N3 | Incremental re-index of an unchanged repo in < 5 s |
| N4 | Graph interaction ≥ 30 fps at 1,000 nodes |
| N5 | Target repository is opened **read-only** — RepoAtlas must never write into it |
| N6 | UI works at 1280×720 and above; usable at 1024 px |
| N7 | Accessible focus states and keyboard navigation for primary controls |
| N8 | No secret file content is ever rendered, stored in citations, or sent to an AI provider |

## 7. Design requirements

Dark, professional, developer-focused. Near-black surfaces (`#0B0D10`–`#141821`), a single restrained
accent, 1 px low-contrast borders, generous spacing on a 4 px grid, monospace for paths and code.
Animations 120–200 ms ease-out, and disabled under `prefers-reduced-motion`. No decorative gradients
beyond subtle surface depth. Graph edges thin and desaturated; verified edges solid, estimated dashed.

## 8. MVP acceptance criteria

The MVP is done when, on a real repository:

1. A repo can be registered, indexed, and browsed.
2. The index contains real symbols extracted from ASTs for JS/TS/Python.
3. The graph shows import edges; clicking a node opens a correct detail panel.
4. Filtering and search work and don't lie about totals.
5. Impact analysis returns inbound dependents with verified/estimated labels and reasons.
6. With AI configured, a question returns an answer with citations that resolve to real file/line ranges.
7. With AI **not** configured, no network request is made at any point.
8. `pytest` and `vitest` suites pass locally.

## 9. Out-of-scope follow-ups (post-MVP)

Remote repo URLs, embeddings, multi-repo workspaces, Go/Java/Rust support, architecture "layers"
detection, PR-diff impact, plugin API.
