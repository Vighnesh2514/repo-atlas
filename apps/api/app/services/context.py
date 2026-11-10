"""Deterministic context packing over Phase 5.1 retrieval.

The builder reuses the search service for candidate generation, then ranks,
deduplicates, validates freshness and packs evidence into an explicit budget.
It never calls a provider, never truncates silently and never returns a stale
item as valid.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.errors import AppError
from app.services.evidence import (
    TYPE_PRIORITY,
    EvidenceCandidate,
    SourceSnapshotCache,
    ValidationOutcome,
    candidate_payload,
    estimate_tokens,
    evidence_type_for,
    validate_candidate,
)
from app.services.repos import get_repository_row
from app.services.search import SearchHit, collect_search_hits, query_tokens

DEFAULT_MAX_ITEMS = 12
DEFAULT_MAX_CHARACTERS = 24_000
DEFAULT_MAX_TOKENS = 6_000
DEFAULT_MAX_LINES_PER_ITEM = 80

MAX_ITEMS_CAP = 50
MAX_CHARACTERS_CAP = 200_000
MAX_TOKENS_CAP = 50_000
MAX_LINES_CAP = 500

HIT_FETCH_LIMIT = 120
MAX_CANDIDATE_POOL = 60

_EXACT_SYMBOL_BONUS = 0.08
_EXACT_FILENAME_BONUS = 0.08
_EXACT_PATH_BONUS = 0.04
_DEPENDENCY_BONUS = 0.02

# Question words that add recall noise without carrying code meaning. Code
# identifiers that happen to be short (for example ``id``) are not removed.
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
    }
)


@dataclass(frozen=True, slots=True)
class ContextBudget:
    max_items: int = DEFAULT_MAX_ITEMS
    max_characters: int = DEFAULT_MAX_CHARACTERS
    max_estimated_tokens: int = DEFAULT_MAX_TOKENS
    max_lines_per_item: int = DEFAULT_MAX_LINES_PER_ITEM

    def normalized(self) -> "ContextBudget":
        return ContextBudget(
            max_items=max(1, min(self.max_items, MAX_ITEMS_CAP)),
            max_characters=max(100, min(self.max_characters, MAX_CHARACTERS_CAP)),
            max_estimated_tokens=max(50, min(self.max_estimated_tokens, MAX_TOKENS_CAP)),
            max_lines_per_item=max(1, min(self.max_lines_per_item, MAX_LINES_CAP)),
        )

    def as_dict(self) -> dict[str, int]:
        return {
            "max_items": self.max_items,
            "max_characters": self.max_characters,
            "max_estimated_tokens": self.max_estimated_tokens,
            "max_lines_per_item": self.max_lines_per_item,
        }


@dataclass(slots=True)
class _Drop:
    candidate: EvidenceCandidate
    reason: str
    outcome: ValidationOutcome | None = None


@dataclass(slots=True)
class _Selected:
    candidate: EvidenceCandidate
    outcome: ValidationOutcome
    snippet: str
    start_line: int
    end_line: int
    truncated: bool
    truncation_reason: str | None


def _collect_context_hits(
    connection: sqlite3.Connection,
    repo_id: int,
    *,
    question: str,
    search_type: str,
    language: str | None,
    directory: str | None,
    terms: list[str],
) -> tuple[list[SearchHit], bool, list[str]]:
    """Broaden recall without changing the Phase 5.1 search implementation.

    The public search endpoint keeps AND semantics for multi-keyword queries.
    A natural-language question usually does not share one chunk with every
    term, so context building also queries each distinct term and merges the
    results by stable result ID. The final ranking still measures how many of
    the original terms each evidence item covers.
    """
    primary, primary_limited = collect_search_hits(
        connection,
        repo_id,
        query=question,
        search_type=search_type,
        language=language,
        directory=directory,
        limit=HIT_FETCH_LIMIT,
    )
    merged: dict[str, SearchHit] = {hit.result_id: hit for hit in primary}
    limited = primary_limited

    unique_terms: list[str] = []
    for term in terms:
        if term not in unique_terms:
            unique_terms.append(term)
    expanded = unique_terms[:8] if len(unique_terms) > 1 else []

    per_term_limit = max(20, HIT_FETCH_LIMIT // max(1, len(expanded)))
    for term in expanded:
        hits, term_limited = collect_search_hits(
            connection,
            repo_id,
            query=term,
            search_type=search_type,
            language=language,
            directory=directory,
            limit=per_term_limit,
        )
        limited = limited or term_limited
        for hit in hits:
            existing = merged.get(hit.result_id)
            if existing is None or hit.score > existing.score:
                merged[hit.result_id] = hit

    return list(merged.values()), limited, expanded


def _file_bindings(
    connection: sqlite3.Connection, repo_id: int, file_ids: list[int]
) -> dict[int, str]:
    """Confirm candidate file IDs still belong to the requested repository."""
    if not file_ids:
        return {}
    placeholders = ",".join("?" for _ in file_ids)
    rows = connection.execute(
        f"""
        SELECT id, rel_path
        FROM files
        WHERE repo_id = ? AND id IN ({placeholders})
        """,
        [repo_id, *file_ids],
    ).fetchall()
    return {int(row["id"]): str(row["rel_path"]) for row in rows}


def _dependency_degrees(
    connection: sqlite3.Connection, repo_id: int, file_ids: list[int]
) -> dict[int, int]:
    if not file_ids:
        return {}
    placeholders = ",".join("?" for _ in file_ids)
    degrees: Counter[int] = Counter()
    for column in ("src_file_id", "dst_file_id"):
        rows = connection.execute(
            f"""
            SELECT {column} AS file_id, COUNT(*) AS links
            FROM edges
            WHERE repo_id = ? AND status = 'resolved'
              AND {column} IN ({placeholders})
            GROUP BY {column}
            """,
            [repo_id, *file_ids],
        ).fetchall()
        for row in rows:
            degrees[int(row["file_id"])] += int(row["links"])
    return dict(degrees)


def _coverage(hit: SearchHit, terms: list[str]) -> tuple[float, tuple[str, ...]]:
    if not terms:
        return 0.0, ()
    if hit.match_type == "code":
        haystack = hit.chunk_text or ""
    elif hit.match_type == "symbol":
        haystack = " ".join(
            part
            for part in (
                hit.symbol_name,
                hit.symbol_qualname,
                hit.rel_path,
                hit.name,
            )
            if part
        )
    else:
        haystack = f"{hit.name} {hit.rel_path}"
    folded = haystack.casefold()
    matched = tuple(term for term in terms if term in folded)
    return len(matched) / len(terms), matched


def _exact_bonus(hit: SearchHit, question: str, evidence_type: str) -> float:
    needle = question.strip().casefold()
    if evidence_type == "file_metadata":
        if hit.name.casefold() == needle:
            return _EXACT_FILENAME_BONUS
        if hit.rel_path.casefold() == needle:
            return _EXACT_PATH_BONUS
        return 0.0
    if hit.match_type == "symbol" and hit.symbol_name is not None:
        if hit.symbol_name.casefold() == needle:
            return _EXACT_SYMBOL_BONUS
    return 0.0


def _ranking_reason(
    hit: SearchHit,
    *,
    base: float,
    coverage: float,
    matched: tuple[str, ...],
    total_terms: int,
    type_priority: float,
    exact_bonus: float,
    dependency_bonus: float,
) -> str:
    parts = [
        f"base search score {base:.2f} ({hit.ranking})",
        f"{len(matched)}/{total_terms} query term(s) present",
        f"evidence type priority {type_priority:.2f}",
    ]
    if exact_bonus:
        parts.append(f"exact match bonus {exact_bonus:.2f}")
    if dependency_bonus:
        parts.append("file participates in resolved dependency links")
    return "; ".join(parts) + "."


def _make_candidate(
    hit: SearchHit, question: str, terms: list[str], degrees: dict[int, int]
) -> EvidenceCandidate:
    evidence_type = evidence_type_for(hit)
    coverage, matched = _coverage(hit, terms)
    total_terms = max(1, len(terms))
    type_priority = TYPE_PRIORITY.get(evidence_type, 0.4)
    exact_bonus = _exact_bonus(hit, question, evidence_type)
    dependency_bonus = _DEPENDENCY_BONUS if degrees.get(hit.file_id, 0) > 0 else 0.0
    base = float(hit.score)
    score = (
        0.50 * base
        + 0.30 * coverage
        + 0.15 * type_priority
        + exact_bonus
        + dependency_bonus
    )
    return EvidenceCandidate(
        hit=hit,
        evidence_type=evidence_type,
        base_score=base,
        type_priority=type_priority,
        coverage=coverage,
        matched_terms=matched,
        total_terms=total_terms,
        exact_bonus=exact_bonus,
        dependency_bonus=dependency_bonus,
        score=round(score, 6),
        ranking_reason=_ranking_reason(
            hit,
            base=base,
            coverage=coverage,
            matched=matched,
            total_terms=total_terms,
            type_priority=type_priority,
            exact_bonus=exact_bonus,
            dependency_bonus=dependency_bonus,
        ),
        start_line=hit.start_line,
        end_line=hit.end_line,
    )


def _sort_key(candidate: EvidenceCandidate) -> tuple[Any, ...]:
    return (
        -candidate.score,
        -TYPE_PRIORITY.get(candidate.evidence_type, 0.4),
        candidate.hit.rel_path,
        candidate.start_line,
        candidate.result_id,
    )


def _deduplicate(
    candidates: list[EvidenceCandidate], max_lines_per_item: int
) -> tuple[list[EvidenceCandidate], list[_Drop]]:
    """Merge overlapping chunks, drop superseded metadata, preserve symbols."""
    ordered = sorted(candidates, key=_sort_key)

    # A file with symbol/code evidence does not also need a file-metadata item.
    rich_files = {
        candidate.hit.file_id
        for candidate in ordered
        if candidate.evidence_type != "file_metadata"
    }
    kept: list[EvidenceCandidate] = []
    dropped: list[_Drop] = []
    seen_symbols: set[int] = set()

    for candidate in ordered:
        if (
            candidate.evidence_type == "file_metadata"
            and candidate.hit.file_id in rich_files
        ):
            dropped.append(_Drop(candidate, "file_metadata_superseded"))
            continue
        if candidate.hit.symbol_id is not None:
            if candidate.hit.symbol_id in seen_symbols:
                dropped.append(_Drop(candidate, "duplicate_symbol"))
                continue
            seen_symbols.add(candidate.hit.symbol_id)
        kept.append(candidate)

    # Merge overlapping/adjacent code chunks per file. Symbols are never merged.
    merged: list[EvidenceCandidate] = []
    chunks_by_file: dict[int, list[EvidenceCandidate]] = defaultdict(list)
    seen_chunk_text: set[tuple[int, str]] = set()
    for candidate in kept:
        if candidate.evidence_type == "code_chunk":
            text = candidate.hit.chunk_text or ""
            key = (candidate.hit.file_id, text)
            if text and key in seen_chunk_text:
                dropped.append(_Drop(candidate, "duplicate_snippet"))
                continue
            if text:
                seen_chunk_text.add(key)
            chunks_by_file[candidate.hit.file_id].append(candidate)
        else:
            merged.append(candidate)

    for file_chunks in chunks_by_file.values():
        file_chunks.sort(
            key=lambda item: (item.start_line, item.end_line, item.result_id)
        )
        group: list[EvidenceCandidate] = []
        for candidate in file_chunks:
            if not group:
                group = [candidate]
                continue
            start = group[0].start_line
            end = max(item.end_line for item in group)
            combined_end = max(end, candidate.end_line)
            overlaps = candidate.start_line <= end + 1
            if overlaps and combined_end - start + 1 <= max_lines_per_item:
                group.append(candidate)
                continue

            merged.append(_merge_chunk_group(group, dropped))
            group = [candidate]
        if group:
            merged.append(_merge_chunk_group(group, dropped))

    # A code chunk that overlaps a retained symbol is redundant source text.
    symbols_by_file: dict[int, list[EvidenceCandidate]] = defaultdict(list)
    for candidate in merged:
        if candidate.evidence_type != "code_chunk":
            symbols_by_file[candidate.hit.file_id].append(candidate)

    final: list[EvidenceCandidate] = []
    for candidate in merged:
        if candidate.evidence_type == "code_chunk":
            overlapping_symbol = next(
                (
                    symbol
                    for symbol in symbols_by_file.get(candidate.hit.file_id, [])
                    if _ranges_overlap(candidate, symbol)
                ),
                None,
            )
            if overlapping_symbol is not None:
                dropped.append(_Drop(candidate, "overlaps_symbol"))
                continue
        final.append(candidate)

    final.sort(key=_sort_key)
    return final, dropped


def _merge_chunk_group(
    group: list[EvidenceCandidate], dropped: list[_Drop]
) -> EvidenceCandidate:
    if len(group) == 1:
        return group[0]
    representative = max(group, key=lambda item: (item.score, -item.start_line))
    for member in group:
        if member is not representative:
            dropped.append(_Drop(member, "merged_overlapping_chunk"))
    start = min(item.start_line for item in group)
    end = max(item.end_line for item in group)
    merged_ids = ",".join(sorted(item.result_id for item in group))
    representative.start_line = start
    representative.end_line = end
    representative.merged_chunks = len(group)
    representative.ranking_reason = (
        f"{representative.ranking_reason} Merged {len(group)} overlapping or "
        f"adjacent code chunks from the same file ({merged_ids})."
    )
    return representative


def _ranges_overlap(left: EvidenceCandidate, right: EvidenceCandidate) -> bool:
    return left.start_line <= right.end_line and right.start_line <= left.end_line


def _fit_snippet(
    lines: list[str], start_line: int, max_chars: int
) -> tuple[str, int, bool]:
    """Pack whole lines into ``max_chars``; keep line numbers honest."""
    if max_chars < 1 or not lines:
        return "", start_line - 1, bool(lines)
    selected: list[str] = []
    used = 0
    for line in lines:
        addition = len(line) + (1 if selected else 0)
        if used + addition > max_chars:
            if not selected:
                selected.append(line[:max_chars])
                used = len(selected[0])
            break
        selected.append(line)
        used += addition
    if not selected:
        return "", start_line - 1, True
    end_line = start_line + len(selected) - 1
    return "\n".join(selected), end_line, len(selected) < len(lines)


def _selected_payload(
    selected: _Selected, repo_id: int, generation: int
) -> dict[str, Any]:
    candidate = selected.candidate
    outcome = selected.outcome
    indexed_hash = candidate.hit.content_hash
    current_hash = outcome.snapshot.sha256 if outcome.snapshot else None
    payload = candidate_payload(candidate)
    payload.update(
        {
            "repo_id": repo_id,
            "start_line": selected.start_line,
            "end_line": selected.end_line,
            "snippet": selected.snippet,
            "character_count": len(selected.snippet),
            "estimated_tokens": estimate_tokens(selected.snippet),
            "truncated": selected.truncated,
            "truncation_reason": selected.truncation_reason,
            "index_generation": generation,
            "content_hash": indexed_hash,
            "validation": {
                "status": "valid",
                "reason": outcome.reason,
                "index_generation": generation,
            },
            "freshness": {
                "status": "valid",
                "indexed_content_hash": indexed_hash,
                "current_content_hash": current_hash,
                "size_bytes": outcome.snapshot.size_bytes if outcome.snapshot else 0,
                "mtime_ns": outcome.snapshot.mtime_ns if outcome.snapshot else 0,
            },
        }
    )
    return payload


def _excluded_payload(
    drop: _Drop, repo_id: int, generation: int
) -> dict[str, Any]:
    payload = candidate_payload(drop.candidate)
    payload.update(
        {
            "repo_id": repo_id,
            "exclusion_reason": drop.reason,
            "validation": (
                {"status": drop.outcome.status, "reason": drop.outcome.reason}
                if drop.outcome is not None
                else None
            ),
            "index_generation": generation,
        }
    )
    return payload


def _empty_context(
    *,
    repo_id: int,
    question: str,
    search_type: str,
    language: str | None,
    directory: str | None,
    budget: ContextBudget,
    generation: int,
    warning: str,
    expanded_terms: list[str] | None = None,
    subquery_count: int = 0,
) -> dict[str, Any]:
    return {
        "repo_id": repo_id,
        "question": question,
        "generation": generation,
        "index_generation": generation,
        "search": {
            "type": search_type,
            "language": language,
            "directory": directory,
            "candidate_count": 0,
            "hit_limit_reached": False,
            "expanded_terms": expanded_terms or [],
            "subquery_count": subquery_count,
        },
        "budget": budget.as_dict(),
        "selected_evidence": [],
        "excluded_evidence": [],
        "evidence_count": 0,
        "excluded_count": 0,
        "character_count": 0,
        "estimated_tokens": 0,
        "completeness": "empty",
        "validation_summary": {
            "valid": 0,
            "stale": 0,
            "missing": 0,
            "inaccessible": 0,
            "rejected_secret": 0,
            "invalid_range": 0,
        },
        "warnings": [warning],
    }


def build_context(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    question: str,
    search_type: str = "all",
    language: str | None = None,
    directory: str | None = None,
    budget: ContextBudget | None = None,
    expected_generation: int | None = None,
) -> dict[str, Any]:
    repository = get_repository_row(connection, repo_id)
    root = Path(repository["root_path"])
    generation = int(repository["index_generation"])
    budget = (budget or ContextBudget()).normalized()
    question = question.strip()
    if not question:
        raise AppError(
            "A question is required.", code="invalid_question", status_code=400
        )

    terms = query_tokens(question)
    searchable_terms = [term for term in terms if term not in _STOPWORDS]
    if not searchable_terms:
        return _empty_context(
            repo_id=repo_id,
            question=question,
            search_type=search_type,
            language=language,
            directory=directory,
            budget=budget,
            generation=generation,
            warning="The question contains no searchable terms.",
        )

    hits, hits_limited, expanded_terms = _collect_context_hits(
        connection,
        repo_id,
        question=question,
        search_type=search_type,
        language=language,
        directory=directory,
        terms=searchable_terms,
    )
    if not hits:
        return _empty_context(
            repo_id=repo_id,
            question=question,
            search_type=search_type,
            language=language,
            directory=directory,
            budget=budget,
            generation=generation,
            warning="No indexed evidence matched the question.",
            expanded_terms=expanded_terms,
            subquery_count=1 + len(expanded_terms),
        )

    degrees = _dependency_degrees(
        connection, repo_id, sorted({hit.file_id for hit in hits})
    )
    candidates = [
        _make_candidate(hit, question, searchable_terms, degrees) for hit in hits
    ]

    # Defense in depth: candidates normally come from repo-scoped SQL, but the
    # validator independently confirms every file ID still belongs to the repo.
    bindings = _file_bindings(
        connection, repo_id, sorted({hit.file_id for hit in hits})
    )
    bound_candidates: list[EvidenceCandidate] = []
    binding_drops: list[_Drop] = []
    for candidate in candidates:
        if bindings.get(candidate.hit.file_id) != candidate.hit.rel_path:
            binding_drops.append(
                _Drop(
                    candidate,
                    "file_not_in_repository",
                    ValidationOutcome("missing", "file_not_in_repository"),
                )
            )
        else:
            bound_candidates.append(candidate)

    deduped, excluded_drops = _deduplicate(
        bound_candidates, budget.max_lines_per_item
    )
    excluded_drops = [*binding_drops, *excluded_drops]

    warnings: list[str] = []
    if hits_limited:
        warnings.append(
            f"Retrieval fetched at most {HIT_FETCH_LIMIT} candidates; narrow the "
            "question or filters for exhaustive coverage."
        )
    if excluded_drops:
        duplicate_count = sum(
            1
            for drop in excluded_drops
            if drop.reason
            in {
                "duplicate_symbol",
                "duplicate_snippet",
                "file_metadata_superseded",
                "overlaps_symbol",
            }
            or drop.reason.startswith("merged")
        )
        if duplicate_count:
            warnings.append(
                f"Deduplication removed {duplicate_count} overlapping or "
                "superseded evidence item(s)."
            )

    pool = deduped[:MAX_CANDIDATE_POOL]
    for candidate in deduped[MAX_CANDIDATE_POOL:]:
        excluded_drops.append(_Drop(candidate, "candidate_limit"))
    if len(deduped) > MAX_CANDIDATE_POOL:
        warnings.append(
            f"Candidate pool limited to {MAX_CANDIDATE_POOL} items after ranking."
        )

    cache = SourceSnapshotCache(root, settings)
    selected: list[_Selected] = []
    validation_counts: Counter[str] = Counter()
    for drop in binding_drops:
        if drop.outcome is not None:
            validation_counts[drop.outcome.status] += 1
    remaining_items = budget.max_items
    remaining_chars = budget.max_characters
    remaining_tokens = budget.max_estimated_tokens
    budget_truncated = False

    for candidate in pool:
        if remaining_items <= 0:
            excluded_drops.append(_Drop(candidate, "item_budget"))
            continue
        outcome = validate_candidate(
            candidate,
            cache=cache,
            expected_generation=expected_generation,
            current_generation=generation,
            max_lines_per_item=budget.max_lines_per_item,
        )
        validation_counts[outcome.status] += 1
        if not outcome.valid:
            excluded_drops.append(_Drop(candidate, outcome.reason, outcome))
            continue

        allowed_chars = min(remaining_chars, remaining_tokens * 4)
        if allowed_chars < 1:
            excluded_drops.append(_Drop(candidate, "character_budget", outcome))
            continue

        lines = outcome.snapshot.lines[
            outcome.start_line - 1 : outcome.end_line
        ] if outcome.snapshot else outcome.snippet.splitlines()
        snippet, end_line, clipped = _fit_snippet(
            lines, outcome.start_line, allowed_chars
        )
        if not snippet:
            excluded_drops.append(_Drop(candidate, "character_budget", outcome))
            continue
        tokens = estimate_tokens(snippet)
        if tokens > remaining_tokens:
            excluded_drops.append(_Drop(candidate, "token_budget", outcome))
            continue

        truncated = outcome.truncated or clipped
        reason = outcome.truncation_reason
        if clipped:
            reason = (
                "token_budget"
                if remaining_tokens * 4 <= remaining_chars
                else "character_budget"
            )
            budget_truncated = True

        selected.append(
            _Selected(
                candidate=candidate,
                outcome=outcome,
                snippet=snippet,
                start_line=outcome.start_line,
                end_line=end_line,
                truncated=truncated,
                truncation_reason=reason,
            )
        )
        remaining_items -= 1
        remaining_chars -= len(snippet)
        remaining_tokens -= tokens

    if budget_truncated:
        warnings.append(
            "Evidence was clipped to fit the configured context budget; "
            "truncation is marked on each affected item."
        )
    elif any(item.truncated for item in selected):
        warnings.append(
            "Some evidence was clipped by the per-item line limit or the end of "
            "the source range; see truncation_reason."
        )
    if any(
        drop.reason in {"item_budget", "character_budget", "token_budget"}
        for drop in excluded_drops
    ):
        warnings.append(
            "Some valid evidence was excluded because the context budget was "
            "reached; it is listed with the budget reason."
        )

    validation_failures = [
        drop
        for drop in excluded_drops
        if drop.outcome is not None and not drop.outcome.valid
    ]
    if any(drop.outcome and drop.outcome.status == "stale" for drop in validation_failures):
        warnings.append(
            "Stale evidence was rejected. Rescan the repository before trusting "
            "the indexed content."
        )
    if any(
        drop.outcome and drop.outcome.status == "rejected_secret"
        for drop in validation_failures
    ):
        warnings.append(
            "Evidence that now matches a credential pattern was rejected."
        )
    if any(
        drop.outcome and drop.outcome.status == "missing"
        for drop in validation_failures
    ):
        warnings.append("Some indexed files no longer exist on disk.")

    latest_row = connection.execute(
        "SELECT index_generation FROM repos WHERE id = ?", (repo_id,)
    ).fetchone()
    latest_generation = (
        int(latest_row["index_generation"]) if latest_row is not None else generation
    )
    if latest_generation != generation:
        warnings.append(
            "The repository index changed while context was being built; all "
            "evidence was rejected. Retry to use the new generation."
        )
        for item in selected:
            excluded_drops.append(
                _Drop(
                    item.candidate,
                    "index_generation_changed",
                    ValidationOutcome(
                        "stale",
                        "index_generation_changed",
                        snapshot=item.outcome.snapshot,
                    ),
                )
            )
            validation_counts["stale"] += 1
        selected = []

    if not selected:
        completeness = "insufficient"
    elif (
        validation_failures
        or budget_truncated
        or len(selected) < len(pool)
        or any(item.truncated for item in selected)
    ):
        completeness = "partial"
    else:
        completeness = "complete"

    selected_payloads = [
        _selected_payload(item, repo_id, generation) for item in selected
    ]
    excluded_payloads = [
        _excluded_payload(drop, repo_id, generation) for drop in excluded_drops
    ]
    character_count = sum(item["character_count"] for item in selected_payloads)
    token_count = sum(item["estimated_tokens"] for item in selected_payloads)

    return {
        "repo_id": repo_id,
        "question": question,
        "generation": generation,
        "index_generation": generation,
        "search": {
            "type": search_type,
            "language": language,
            "directory": directory,
            "candidate_count": len(candidates),
            "hit_limit_reached": hits_limited,
            "expanded_terms": expanded_terms,
            "subquery_count": 1 + len(expanded_terms),
        },
        "budget": budget.as_dict(),
        "selected_evidence": selected_payloads,
        "excluded_evidence": excluded_payloads,
        "evidence_count": len(selected_payloads),
        "excluded_count": len(excluded_payloads),
        "character_count": character_count,
        "estimated_tokens": token_count,
        "completeness": completeness,
        "validation_summary": {
            status: int(validation_counts.get(status, 0))
            for status in (
                "valid",
                "stale",
                "missing",
                "inaccessible",
                "rejected_secret",
                "invalid_range",
            )
        },
        "warnings": warnings,
    }
