"""Symbols, imports, dependencies and index statistics endpoints."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.v1.repos import ScanRunResponse
from app.db.session import get_db
from app.services import intelligence as intelligence_service

router = APIRouter(prefix="/repos", tags=["intelligence"])

SymbolKind = Literal[
    "function",
    "method",
    "class",
    "interface",
    "type_alias",
    "enum",
    "variable",
    "module",
    "decorator",
]


class SymbolResponse(BaseModel):
    id: int
    repo_id: int
    file_id: int
    file_path: str
    parent_id: int | None
    name: str
    qualname: str
    kind: str
    start_line: int
    start_col: int
    end_line: int
    end_col: int
    signature: str | None
    is_exported: bool
    visibility: str | None
    parameters: list[str]
    language: str | None
    doc: str | None


class FileParseMeta(BaseModel):
    path: str
    parse_status: str
    parse_error: str | None
    symbol_count: int
    import_count: int


class SymbolListResponse(BaseModel):
    repo_id: int
    file: FileParseMeta | None
    total: int
    symbols: list[SymbolResponse]


class ImportResponse(BaseModel):
    id: int
    module: str
    imported_name: str | None
    alias: str | None
    import_type: str | None
    is_type_only: bool
    kind: str
    line: int
    col: int
    status: str
    confidence: str
    resolution: str
    reason: str | None
    path: str | None
    target_path: str | None


class ImportListResponse(BaseModel):
    repo_id: int
    path: str
    total: int
    imports: list[ImportResponse]


class DependencySummary(BaseModel):
    total: int
    resolved: int
    unresolved: int
    external: int
    ambiguous: int


class DependencyResponse(BaseModel):
    repo_id: int
    path: str
    direction: str
    summary: DependencySummary
    dependencies: list[ImportResponse]


class StatisticsModel(BaseModel):
    files_total: int
    files_supported: int
    files_parsed: int
    files_failed: int
    files_skipped: int
    symbols: int
    imports: int
    dependencies: dict[str, int]
    by_kind: dict[str, int]
    by_language: dict[str, int]


class ParseErrorResponse(BaseModel):
    path: str
    status: str
    error: str | None


class IntelligenceResponse(BaseModel):
    repo_id: int
    statistics: StatisticsModel
    parse_errors: list[ParseErrorResponse]
    run: ScanRunResponse | None


@router.get("/{repo_id}/symbols", response_model=SymbolListResponse, summary="List or search symbols")
def list_symbols(
    repo_id: int,
    path: str | None = Query(default=None, max_length=4096),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    kind: SymbolKind | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return intelligence_service.list_symbols(
        connection, repo_id, path=path, query=q, kind=kind, limit=limit
    )


@router.get("/{repo_id}/imports", response_model=ImportListResponse, summary="Imports declared by a file")
def list_imports(
    repo_id: int,
    path: str = Query(min_length=1, max_length=4096),
    limit: int = Query(default=500, ge=1, le=1000),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return intelligence_service.list_imports(connection, repo_id, path=path, limit=limit)


@router.get(
    "/{repo_id}/dependencies",
    response_model=DependencyResponse,
    summary="Resolved dependencies for a file",
)
def get_dependencies(
    repo_id: int,
    path: str = Query(min_length=1, max_length=4096),
    direction: Literal["outbound", "inbound", "both"] = Query(default="outbound"),
    limit: int = Query(default=500, ge=1, le=1000),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return intelligence_service.get_dependencies(
        connection, repo_id, path=path, direction=direction, limit=limit
    )


@router.get(
    "/{repo_id}/intelligence",
    response_model=IntelligenceResponse,
    summary="Parsing statistics and errors",
)
def get_intelligence(
    repo_id: int,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return intelligence_service.get_statistics(connection, repo_id)
