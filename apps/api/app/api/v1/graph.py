"""Graph endpoints: overview, statistics, nodes, edges, search and neighborhood."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.analysis.graph import (
    GraphFilters,
    GraphLimits,
    edges_page,
    neighborhood_payload,
    node_details,
    nodes_page,
    normalize_directory_filter,
    normalize_extension,
    overview_payload,
    search_nodes,
    statistics_payload,
)
from app.analysis.graph_cache import get_repository_graph
from app.services.repos import ensure_current_generation
from app.core.config import Settings
from app.db.session import get_db

router = APIRouter(prefix="/repos", tags=["graph"])

_MAX_NODE_LIMIT = 500
_MAX_EDGE_LIMIT = 1000
_MAX_NEIGHBORHOOD_NODES = 200
_MAX_NEIGHBORHOOD_EDGES = 500


class ImportDeclarationResponse(BaseModel):
    module: str
    imported_name: str | None
    alias: str | None
    import_type: str | None
    kind: str
    is_type_only: bool
    line: int
    status: str
    confidence: str
    resolution: str
    reason: str | None


class GraphNodeResponse(BaseModel):
    id: int
    name: str
    path: str
    dir_path: str
    extension: str
    language: str | None
    symbol_count: int
    import_count: int
    parse_status: str
    size_bytes: int
    external_imports: int
    unresolved_imports: int
    ambiguous_imports: int
    in_degree: int
    out_degree: int
    is_isolated: bool


class GraphEdgeResponse(BaseModel):
    id: str
    source: int
    target: int
    source_path: str
    target_path: str
    import_count: int
    verified_count: int
    confidence: str
    status: str
    imports: list[ImportDeclarationResponse]


class GraphFiltersResponse(BaseModel):
    directory: str
    language: str | None
    extension: str | None
    query: str | None
    include_isolated: bool


class GraphMetaResponse(BaseModel):
    total_nodes: int
    total_edges: int
    returned_nodes: int
    returned_edges: int
    omitted_nodes: int
    omitted_edges: int
    limited: bool
    node_limit: int
    edge_limit: int
    filters: GraphFiltersResponse
    suggestion: str | None


class TopFileResponse(BaseModel):
    id: int
    name: str
    path: str
    count: int


class GraphStatisticsResponse(BaseModel):
    files: int
    resolved_pairs: int
    resolved_imports: int
    isolated_files: int
    weak_components: int
    largest_component: int
    external_imports: int
    unresolved_imports: int
    ambiguous_imports: int
    parse_error_files: int
    languages: dict[str, int]
    directories: dict[str, int]
    top_inbound: list[TopFileResponse]
    top_outbound: list[TopFileResponse]


class GraphOverviewResponse(BaseModel):
    repo_id: int
    generation: int
    nodes: list[GraphNodeResponse]
    edges: list[GraphEdgeResponse]
    statistics: GraphStatisticsResponse
    meta: GraphMetaResponse


class GraphNodeListResponse(BaseModel):
    repo_id: int
    generation: int
    total: int
    limit: int
    offset: int
    nodes: list[GraphNodeResponse]
    filters: GraphFiltersResponse


class GraphEdgeListResponse(BaseModel):
    repo_id: int
    generation: int
    total: int
    limit: int
    offset: int
    status: str
    edges: list[GraphEdgeResponse]
    filters: GraphFiltersResponse


class GraphSearchResponse(BaseModel):
    repo_id: int
    query: str
    total: int
    nodes: list[GraphNodeResponse]


class GraphRelationshipResponse(BaseModel):
    node: GraphNodeResponse
    import_count: int
    imports: list[ImportDeclarationResponse]


class GraphNodeDetailsResponse(BaseModel):
    id: int
    name: str
    path: str
    dir_path: str
    extension: str
    language: str | None
    symbol_count: int
    import_count: int
    parse_status: str
    size_bytes: int
    external_imports: int
    unresolved_imports: int
    ambiguous_imports: int
    in_degree: int
    out_degree: int
    is_isolated: bool
    incoming: list[GraphRelationshipResponse]
    outgoing: list[GraphRelationshipResponse]
    incoming_files: list[str]
    outgoing_files: list[str]
    non_resolved: list[ImportDeclarationResponse]


class GraphNodeDetailEnvelope(BaseModel):
    repo_id: int
    generation: int
    node: GraphNodeDetailsResponse


class GraphNeighborhoodMetaResponse(BaseModel):
    total_reachable: int
    returned_nodes: int
    returned_edges: int
    omitted_nodes: int
    omitted_edges: int
    limited: bool
    node_limit: int
    edge_limit: int
    depth: int
    direction: str
    suggestion: str | None


class GraphNeighborhoodResponse(BaseModel):
    repo_id: int
    generation: int
    seed: GraphNodeResponse
    depth: int
    direction: str
    nodes: list[GraphNodeResponse]
    edges: list[GraphEdgeResponse]
    meta: GraphNeighborhoodMetaResponse


def _filters(
    directory: str | None,
    language: str | None,
    ext: str | None,
    q: str | None,
    include_isolated: bool,
) -> GraphFilters:
    return GraphFilters(
        directory=normalize_directory_filter(directory),
        language=language.strip() if language and language.strip() else None,
        extension=normalize_extension(ext),
        query=q.strip() if q and q.strip() else None,
        include_isolated=include_isolated,
    )


def _limits(
    settings: Settings,
    max_nodes: int | None,
    max_edges: int | None,
    *,
    neighborhood: bool = False,
) -> GraphLimits:
    if neighborhood:
        nodes = (
            max_nodes
            if max_nodes is not None
            else settings.graph_neighborhood_nodes
        )
        edges = (
            max_edges
            if max_edges is not None
            else settings.graph_neighborhood_edges
        )
        return GraphLimits(
            max_nodes=min(nodes, _MAX_NEIGHBORHOOD_NODES),
            max_edges=min(edges, _MAX_NEIGHBORHOOD_EDGES),
        )

    nodes = max_nodes if max_nodes is not None else settings.graph_max_nodes
    edges = max_edges if max_edges is not None else settings.graph_max_edges
    return GraphLimits(
        max_nodes=min(nodes, _MAX_NODE_LIMIT), max_edges=min(edges, _MAX_EDGE_LIMIT)
    )


@router.get("/{repo_id}/graph", response_model=GraphOverviewResponse, summary="Repository graph overview")
def get_graph_overview(
    repo_id: int,
    request: Request,
    directory: str | None = Query(default=None, max_length=4096),
    language: str | None = Query(default=None, max_length=40),
    ext: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    include_isolated: bool = Query(default=True),
    max_nodes: int | None = Query(default=None, ge=1, le=_MAX_NODE_LIMIT),
    max_edges: int | None = Query(default=None, ge=1, le=_MAX_EDGE_LIMIT),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    view = get_repository_graph(connection, repo_id)
    filters = _filters(directory, language, ext, q, include_isolated)
    limits = _limits(request.app.state.settings, max_nodes, max_edges)
    return overview_payload(view, filters, limits)


@router.get(
    "/{repo_id}/graph/statistics",
    response_model=GraphStatisticsResponse,
    summary="Graph statistics calculated with NetworkX",
)
def get_graph_statistics(
    repo_id: int,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    view = get_repository_graph(connection, repo_id)
    return statistics_payload(view)


@router.get("/{repo_id}/graph/nodes", response_model=GraphNodeListResponse, summary="Paged graph nodes")
def get_graph_nodes(
    repo_id: int,
    directory: str | None = Query(default=None, max_length=4096),
    language: str | None = Query(default=None, max_length=40),
    ext: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    include_isolated: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    view = get_repository_graph(connection, repo_id)
    filters = _filters(directory, language, ext, q, include_isolated)
    return nodes_page(view, filters, limit=limit, offset=offset)


@router.get("/{repo_id}/graph/edges", response_model=GraphEdgeListResponse, summary="Paged resolved graph edges")
def get_graph_edges(
    repo_id: int,
    directory: str | None = Query(default=None, max_length=4096),
    language: str | None = Query(default=None, max_length=40),
    ext: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    include_isolated: bool = Query(default=True),
    status: Literal["resolved"] = Query(default="resolved"),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    view = get_repository_graph(connection, repo_id)
    filters = _filters(directory, language, ext, q, include_isolated)
    return edges_page(view, filters, limit=limit, offset=offset)


@router.get("/{repo_id}/graph/search", response_model=GraphSearchResponse, summary="Search graph nodes")
def search_graph_nodes(
    repo_id: int,
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    view = get_repository_graph(connection, repo_id)
    return search_nodes(view, q, limit)


@router.get(
    "/{repo_id}/graph/nodes/{file_id}",
    response_model=GraphNodeDetailEnvelope,
    summary="Node details with incoming and outgoing relationships",
)
def get_graph_node(
    repo_id: int,
    file_id: int,
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    view = get_repository_graph(connection, repo_id)
    return node_details(view, file_id)


@router.get(
    "/{repo_id}/graph/neighborhood",
    response_model=GraphNeighborhoodResponse,
    summary="Selected node neighborhood",
)
def get_graph_neighborhood(
    repo_id: int,
    request: Request,
    file_id: int = Query(ge=1),
    generation: int | None = Query(default=None, ge=0),
    depth: int = Query(default=1, ge=1, le=5),
    direction: Literal["both", "inbound", "outbound"] = Query(default="both"),
    max_nodes: int | None = Query(default=None, ge=1, le=_MAX_NEIGHBORHOOD_NODES),
    max_edges: int | None = Query(default=None, ge=1, le=_MAX_NEIGHBORHOOD_EDGES),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    view = get_repository_graph(connection, repo_id)
    limits = _limits(request.app.state.settings, max_nodes, max_edges, neighborhood=True)
    return neighborhood_payload(
        view, file_id, depth=depth, direction=direction, limits=limits
    )
