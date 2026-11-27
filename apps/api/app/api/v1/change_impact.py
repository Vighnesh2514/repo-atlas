"""Repository-scoped change impact analysis endpoint."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.analysis.change_impact import ChangeImpactLimits, analyze_change_impact
from app.api.v1.impact import ImpactNodeResponse
from app.db.session import get_db
from app.git.repository import inspect_repository, require_exact_repository
from app.git.runner import GitRunner
from app.services.repos import get_repository_row

router = APIRouter(prefix="/repos", tags=["change-impact"])

_MAX_DEPTH = 10
_MAX_NODES = 500
_MAX_EDGES = 1000
_MAX_CHANGED_FILES = 200


class ChangedSymbolResponse(BaseModel):
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    signature: str | None
    is_exported: bool
    change: Literal["added", "modified", "deleted", "renamed"]
    ambiguous: bool
    old_name: str | None = None
    old_qualname: str | None = None
    old_start_line: int | None = None
    old_end_line: int | None = None
    old_signature: str | None = None


class SymbolCountsResponse(BaseModel):
    added: int
    modified: int
    deleted: int
    renamed: int
    total: int


class SymbolAnalysisResponse(BaseModel):
    status: Literal["complete", "partial", "unavailable"]
    reason: str | None
    base_available: bool
    current_available: bool
    language: str | None
    added: list[ChangedSymbolResponse]
    modified: list[ChangedSymbolResponse]
    deleted: list[ChangedSymbolResponse]
    renamed: list[ChangedSymbolResponse]
    counts: SymbolCountsResponse
    truncated: bool


class ChangedFileResponse(BaseModel):
    path: str
    old_path: str | None
    change_type: str
    staged: bool
    unstaged: bool
    untracked: bool
    binary: bool
    additions: int | None
    deletions: int | None
    index_state: str
    indexed: bool
    warnings: list[str]
    symbol_analysis: SymbolAnalysisResponse


class StaleFileResponse(BaseModel):
    path: str
    reason: str
    components: list[str]


class FreshnessResponse(BaseModel):
    state: Literal["current", "partially_current", "stale", "unavailable"]
    checked_files: int
    total_indexed_files: int
    stale_count: int
    stale_files: list[StaleFileResponse]
    truncated: bool
    scan_in_progress: bool
    reindex_recommended: bool
    generation: int
    last_indexed_at: str | None
    content_verified: bool
    verified_files: int
    hash_checked_files: int
    hash_budget_bytes: int
    message: str


class ChangeImpactNodeResponse(ImpactNodeResponse):
    impacted_by: list[str]
    confidence: Literal["verified", "estimated"]
    changed_file: bool
    evidence: Literal["static_import"]


class SuggestedTestResponse(BaseModel):
    path: str
    evidence: Literal["discovered", "heuristic"]
    reasons: list[str]
    confidence: Literal["verified", "estimated", "heuristic"]
    direct: bool
    depth: int
    dependency_chain: list[str]
    impacted_by: list[str]


class DependencyChainResponse(BaseModel):
    seed_path: str
    dependent_path: str
    chain: list[str]
    depth: int
    confidence: Literal["verified", "estimated"]
    relationship: str


class ChangeImpactSummaryResponse(BaseModel):
    changed_file_count: int
    changed_symbol_count: int
    added_symbol_count: int
    modified_symbol_count: int
    deleted_symbol_count: int
    renamed_symbol_count: int
    direct_count: int
    indirect_count: int
    affected_count: int
    test_count: int
    discovered_test_count: int
    heuristic_test_count: int
    max_depth_reached: int
    cycle_detected: bool
    partial: bool
    truncated: bool
    impact_verified: bool
    freshness_state: str
    ranking_note: str


class ChangeImpactMetaResponse(BaseModel):
    max_changed_files: int
    returned_changed_files: int
    max_symbols_per_file: int
    returned_symbols: int
    max_depth: int
    max_nodes: int
    max_edges: int
    returned_nodes: int
    max_chains: int
    returned_chains: int
    max_tests: int
    returned_tests: int
    changed_truncated: bool
    symbols_truncated: bool
    seeds_truncated: bool
    impact_truncated: bool
    tests_truncated: bool
    truncated: bool
    warnings: list[str]
    suggestion: str | None


class ChangeImpactResponse(BaseModel):
    repo_id: int
    generation: int
    git: dict[str, object]
    freshness: FreshnessResponse
    changed_files: list[ChangedFileResponse]
    direct_dependents: list[ChangeImpactNodeResponse]
    indirect_dependents: list[ChangeImpactNodeResponse]
    dependency_chains: list[DependencyChainResponse]
    suggested_tests: list[SuggestedTestResponse]
    cycle_groups: list[list[str]]
    summary: ChangeImpactSummaryResponse
    limitations: list[str]
    meta: ChangeImpactMetaResponse


@router.get(
    "/{repo_id}/change-impact",
    response_model=ChangeImpactResponse,
    summary="Analyze the impact of current Git changes",
)
def get_change_impact(
    repo_id: int,
    request: Request,
    depth: int = Query(default=5, ge=1, le=_MAX_DEPTH),
    max_nodes: int = Query(default=300, ge=1, le=_MAX_NODES),
    max_edges: int = Query(default=800, ge=1, le=_MAX_EDGES),
    max_changed_files: int = Query(
        default=_MAX_CHANGED_FILES, ge=1, le=_MAX_CHANGED_FILES
    ),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    get_repository_row(connection, repo_id)
    runner = GitRunner(request.app.state.settings)
    context = require_exact_repository(inspect_repository(connection, repo_id, runner))
    return analyze_change_impact(
        connection,
        repo_id,
        context,
        runner,
        request.app.state.settings,
        limits=ChangeImpactLimits(
            max_depth=depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            max_changed_files=max_changed_files,
        ),
    )
