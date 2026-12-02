"""Transitive impact analysis endpoints."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.analysis.impact import ImpactLimits, analyze_impact
from app.services.repos import ensure_current_generation
from app.api.v1.graph import (
    GraphEdgeResponse,
    GraphNodeResponse,
    ImportDeclarationResponse,
)
from app.db.session import get_db

router = APIRouter(prefix="/repos", tags=["impact"])

_MAX_DEPTH = 10
_MAX_NODES = 500
_MAX_EDGES = 1000


class ImpactSymbolResponse(BaseModel):
    id: int
    repo_id: int
    file_id: int
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    signature: str | None
    is_exported: bool
    visibility: str | None


class ImpactNodeResponse(GraphNodeResponse):
    depth: int
    direct: bool
    is_test: bool
    score: int
    score_factors: list[str]
    dependency_chain: list[str]
    dependency_target: str | None
    dependency_imports: list[ImportDeclarationResponse]
    imported_names: list[str]
    symbol_match: bool
    symbol_match_ambiguous: bool
    symbol_match_reason: str | None
    relationship: Literal[
        "selected_file",
        "direct_symbol_name_import",
        "direct_symbol_name_ambiguous",
        "direct_file_import",
        "indirect_file_import",
    ]
    test_reasons: list[str]
    in_cycle: bool


class ImpactEdgeResponse(GraphEdgeResponse):
    impact_role: Literal["propagation", "context"]


class ImpactSummaryResponse(BaseModel):
    direct_count: int
    indirect_count: int
    affected_count: int
    affected_total: int
    direct_available: int
    test_count: int
    symbol_related_count: int
    ambiguous_symbol_match_count: int
    max_depth_reached: int
    cycle_detected: bool
    truncated: bool
    partial: bool
    ranking_note: str


class ImpactMetaResponse(BaseModel):
    depth: int
    max_depth: int
    max_nodes: int
    max_edges: int
    returned_nodes: int
    discovered_nodes: int
    returned_edges: int
    direct_available: int
    limited: bool
    truncated_nodes: bool
    truncated_edges: bool
    discovery_truncated: bool
    suggestion: str | None


class ImpactResponse(BaseModel):
    repo_id: int
    generation: int
    path: str
    seed: ImpactNodeResponse
    symbols: list[ImpactSymbolResponse]
    symbols_total: int
    selected_symbol: ImpactSymbolResponse | None
    selected_symbol_ambiguous: bool
    selected_symbol_duplicate_count: int
    summary: ImpactSummaryResponse
    direct_dependents: list[ImpactNodeResponse]
    indirect_dependents: list[ImpactNodeResponse]
    test_candidates: list[ImpactNodeResponse]
    nodes: list[ImpactNodeResponse]
    edges: list[ImpactEdgeResponse]
    cycle_groups: list[list[str]]
    limitations: list[str]
    meta: ImpactMetaResponse


@router.get(
    "/{repo_id}/impact",
    response_model=ImpactResponse,
    summary="Transitive reverse dependency impact analysis",
)
def get_impact(
    repo_id: int,
    path: str = Query(min_length=1, max_length=4096),
    symbol_id: int | None = Query(default=None, ge=1),
    generation: int | None = Query(default=None, ge=0),
    depth: int = Query(default=5, ge=1, le=_MAX_DEPTH),
    max_nodes: int = Query(default=200, ge=1, le=_MAX_NODES),
    max_edges: int = Query(default=600, ge=1, le=_MAX_EDGES),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    return analyze_impact(
        connection,
        repo_id,
        path=path,
        symbol_id=symbol_id,
        limits=ImpactLimits(max_depth=depth, max_nodes=max_nodes, max_edges=max_edges),
    )
