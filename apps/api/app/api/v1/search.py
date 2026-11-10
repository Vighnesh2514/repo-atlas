"""Repository-scoped source search and evidence endpoints (Phase 5.1)."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.db.session import get_db
from app.services import search as search_service

router = APIRouter(prefix="/repos", tags=["search"])

SearchType = Literal["auto", "all", "filename", "path", "symbol", "code"]


class SearchSymbolResponse(BaseModel):
    id: int
    name: str
    qualname: str
    kind: str


class SearchResultResponse(BaseModel):
    id: str
    repo_id: int
    file_id: int
    path: str
    name: str
    language: str | None
    size_bytes: int
    match_type: str
    symbol: SearchSymbolResponse | None
    line: int
    start_line: int
    end_line: int
    snippet: str
    score: float
    ranking: str
    stale: bool


class SearchFiltersResponse(BaseModel):
    language: str | None
    directory: str


class SearchResponse(BaseModel):
    repo_id: int
    generation: int
    query: str
    type: str
    filters: SearchFiltersResponse
    page: int
    page_size: int
    total: int
    total_is_exact: bool
    limited: bool
    has_more: bool
    results: list[SearchResultResponse]


class EvidenceLineResponse(BaseModel):
    number: int
    text: str


class EvidenceResponse(BaseModel):
    repo_id: int
    generation: int
    file_id: int
    path: str
    name: str
    language: str | None
    size_bytes: int
    line_count: int
    start_line: int
    end_line: int
    truncated: bool
    stale: bool
    current_size_bytes: int
    current_mtime_ns: int
    lines: list[EvidenceLineResponse]
    content: str


@router.get(
    "/{repo_id}/search",
    response_model=SearchResponse,
    summary="Search files, paths, symbols and source code",
)
def search_repository(
    repo_id: int,
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    type: SearchType = Query(default="auto"),
    language: str | None = Query(default=None, max_length=40),
    directory: str | None = Query(default=None, max_length=4096),
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int | None = Query(default=None, ge=1, le=search_service.MAX_PAGE_SIZE),
    limit: int | None = Query(default=None, ge=1, le=search_service.MAX_PAGE_SIZE),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    effective_page_size = (
        page_size
        if page_size is not None
        else limit
        if limit is not None
        else search_service.DEFAULT_PAGE_SIZE
    )
    return search_service.search_repository(
        connection,
        repo_id,
        request.app.state.settings,
        query=q,
        search_type=type,
        language=language,
        directory=directory,
        page=page,
        page_size=effective_page_size,
    )


@router.get(
    "/{repo_id}/evidence",
    response_model=EvidenceResponse,
    summary="Read an exact repository-contained source line range",
)
def get_evidence(
    repo_id: int,
    request: Request,
    path: str = Query(min_length=1, max_length=4096),
    start_line: int = Query(default=1, ge=1),
    end_line: int | None = Query(default=None, ge=1),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return search_service.get_evidence(
        connection,
        repo_id,
        request.app.state.settings,
        path=path,
        start_line=start_line,
        end_line=end_line,
    )
