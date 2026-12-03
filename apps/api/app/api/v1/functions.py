"""Function-level call graph, callers/callees and call impact endpoints."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.db.session import get_db
from app.services import calls as call_service
from app.services.repos import ensure_current_generation

router = APIRouter(prefix="/repos", tags=["functions"])

_MAX_DEPTH = 8
_MAX_NODES = 400
_MAX_EDGES = 800
_MAX_IMPACT_DEPTH = 10
_MAX_IMPACT_NODES = 500


class FunctionResponse(BaseModel):
    id: int
    repo_id: int
    file_id: int
    file_path: str
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    signature: str | None
    is_exported: bool
    visibility: str | None
    language: str | None
    outgoing_calls: int
    incoming_calls: int
    unresolved_calls: int


class FunctionFileResponse(BaseModel):
    dir_path: str
    extension: str
    size_bytes: int
    parse_status: str
    line_count: int


class FunctionDetailResponse(BaseModel):
    repo_id: int
    generation: int
    function: FunctionResponse
    file: FunctionFileResponse | None


class FunctionListResponse(BaseModel):
    repo_id: int
    generation: int
    total: int
    limit: int
    offset: int
    functions: list[FunctionResponse]


class FunctionGraphNodeResponse(FunctionResponse):
    depth: int


class FunctionGraphEdgeResponse(BaseModel):
    id: int
    source_symbol_id: int
    target_symbol_id: int
    source_qualname: str
    target_qualname: str
    source_name: str
    target_name: str
    source_path: str
    target_path: str
    line: int
    col: int
    callee: str
    status: str
    confidence: str
    resolution: str
    reason: str | None


class UnresolvedCallResponse(BaseModel):
    id: int
    source_symbol_id: int
    source_qualname: str
    source_path: str
    callee: str
    callee_name: str | None
    line: int
    col: int
    status: str
    confidence: str
    resolution: str
    reason: str | None


class FunctionGraphMetaResponse(BaseModel):
    returned_nodes: int
    returned_edges: int
    omitted_nodes: int
    omitted_edges: int
    node_limit: int
    edge_limit: int
    depth: int
    direction: str
    limited: bool
    suggestion: str | None


class FunctionGraphResponse(BaseModel):
    repo_id: int
    generation: int
    seed_symbol_id: int
    depth: int
    direction: str
    nodes: list[FunctionGraphNodeResponse]
    edges: list[FunctionGraphEdgeResponse]
    unresolved_calls: list[UnresolvedCallResponse]
    meta: FunctionGraphMetaResponse


class CallSiteResponse(BaseModel):
    line: int
    col: int
    callee: str
    confidence: str
    resolution: str


class ImpactFunctionResponse(FunctionResponse):
    depth: int
    direct: bool
    dependency_chain: list[str]
    call_site: CallSiteResponse | None
    explanation: str
    relationship: Literal["direct_caller", "transitive_caller"]


class ImpactSummaryResponse(BaseModel):
    direct_count: int
    transitive_count: int
    affected_count: int
    affected_total: int
    affected_files: int
    max_depth_reached: int
    truncated: bool


class FunctionImpactResponse(BaseModel):
    repo_id: int
    generation: int
    seed: FunctionResponse
    depth: int
    summary: ImpactSummaryResponse
    affected_functions: list[ImpactFunctionResponse]
    affected_files: list[str]
    limitations: list[str]


@router.get(
    "/{repo_id}/functions",
    response_model=FunctionListResponse,
    summary="List and search functions and methods",
)
def get_functions(
    repo_id: int,
    q: str | None = Query(default=None, max_length=200),
    path: str | None = Query(default=None, max_length=4096),
    kind: Literal["function", "method"] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return call_service.list_functions(
        connection, repo_id, query=q, path=path, kind=kind, limit=limit, offset=offset
    )


@router.get(
    "/{repo_id}/functions/{symbol_id}",
    response_model=FunctionDetailResponse,
    summary="Function details",
)
def get_function(
    repo_id: int,
    symbol_id: int,
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    return call_service.get_function(connection, repo_id, symbol_id)


@router.get(
    "/{repo_id}/functions/{symbol_id}/graph",
    response_model=FunctionGraphResponse,
    summary="Resolved call neighbourhood plus unresolved call sites",
)
def get_function_graph(
    repo_id: int,
    symbol_id: int,
    generation: int | None = Query(default=None, ge=0),
    depth: int = Query(default=1, ge=1, le=_MAX_DEPTH),
    direction: Literal["both", "incoming", "outgoing"] = Query(default="both"),
    max_nodes: int = Query(default=100, ge=1, le=_MAX_NODES),
    max_edges: int = Query(default=300, ge=1, le=_MAX_EDGES),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    return call_service.function_graph(
        connection,
        repo_id,
        symbol_id,
        limits=call_service.GraphLimits(
            depth=depth,
            direction=direction,
            max_nodes=max_nodes,
            max_edges=max_edges,
        ),
    )


@router.get(
    "/{repo_id}/functions/{symbol_id}/impact",
    response_model=FunctionImpactResponse,
    summary="Direct and transitive callers affected by a function change",
)
def get_function_impact(
    repo_id: int,
    symbol_id: int,
    generation: int | None = Query(default=None, ge=0),
    depth: int = Query(default=5, ge=1, le=_MAX_IMPACT_DEPTH),
    max_nodes: int = Query(default=200, ge=1, le=_MAX_IMPACT_NODES),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    return call_service.function_impact(
        connection, repo_id, symbol_id, depth=depth, max_nodes=max_nodes
    )
