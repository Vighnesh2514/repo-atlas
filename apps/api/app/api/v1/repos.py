"""Repository, tree, file, search and scan endpoints."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from app.db.session import get_db
from app.indexer.service import start_scan
from app.services import repos as repo_service

router = APIRouter(prefix="/repos", tags=["repositories"])


class CreateRepositoryRequest(BaseModel):
    path: str = Field(
        min_length=1,
        max_length=4096,
        description="Absolute path to a local directory.",
        examples=["C:\\projects\\my-app"],
    )


class RepositoryResponse(BaseModel):
    id: int
    name: str
    root_path: str
    is_git: bool
    git_branch: str | None
    status: str
    created_at: str
    last_indexed_at: str | None
    index_generation: int
    file_count: int
    directory_count: int
    supported_file_count: int
    total_size_bytes: int
    symbol_count: int
    import_count: int
    dependency_count: int


class RepositoryListResponse(BaseModel):
    repositories: list[RepositoryResponse]
    total: int


class ScanRunResponse(BaseModel):
    id: int
    repo_id: int
    status: str
    trigger: str
    started_at: str | None
    finished_at: str | None
    files_seen: int
    files_indexed: int
    directories_seen: int
    skipped_directories: int
    skipped_files: int
    truncated: bool
    error_message: str | None
    files_parsed: int
    files_parse_failed: int
    symbols_extracted: int
    imports_extracted: int
    dependencies_resolved: int


class ScanStatusResponse(BaseModel):
    run: ScanRunResponse | None


class ScanStartResponse(BaseModel):
    run_id: int
    status: str


class TreeEntryResponse(BaseModel):
    type: Literal["directory", "file"]
    name: str
    path: str
    size_bytes: int | None = None
    ext: str | None = None
    language: str | None = None
    parse_status: str | None = None
    skip_reason: str | None = None
    file_count: int | None = None
    directory_count: int | None = None
    child_count: int | None = None


class TreeResponse(BaseModel):
    repo_id: int
    path: str
    indexed: bool
    entries: list[TreeEntryResponse]


class FileContentResponse(BaseModel):
    repo_id: int
    path: str
    name: str
    language: str | None
    extension: str
    size_bytes: int
    line_count: int
    content: str
    parse_status: str
    parse_error: str | None
    symbol_count: int
    import_count: int


class SearchResultResponse(BaseModel):
    name: str
    path: str
    size_bytes: int
    language: str | None


class SearchResponse(BaseModel):
    query: str
    total: int
    results: list[SearchResultResponse]


@router.post("", response_model=RepositoryResponse, status_code=201, summary="Register a local repository")
def create_repository(
    payload: CreateRepositoryRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return repo_service.create_repository(connection, payload.path, request.app.state.settings)


@router.get("", response_model=RepositoryListResponse, summary="List registered repositories")
def list_repositories(
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    repositories = repo_service.list_repositories(connection)
    return {"repositories": repositories, "total": len(repositories)}


@router.get("/{repo_id}", response_model=RepositoryResponse, summary="Get repository details")
def get_repository(
    repo_id: int,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return repo_service.get_repository(connection, repo_id)


@router.delete("/{repo_id}", status_code=204, summary="Remove a repository from RepoAtlas")
def delete_repository(
    repo_id: int,
    connection: sqlite3.Connection = Depends(get_db),
) -> Response:
    repo_service.delete_repository(connection, repo_id)
    return Response(status_code=204)


@router.post("/{repo_id}/scan", response_model=ScanStartResponse, status_code=202, include_in_schema=False)
@router.post(
    "/{repo_id}/index",
    response_model=ScanStartResponse,
    status_code=202,
    summary="Run code intelligence indexing",
)
def start_repository_scan(
    repo_id: int,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    repo_service.get_repository(connection, repo_id)
    run_id = start_scan(repo_id, request.app.state.settings)
    return {"run_id": run_id, "status": "queued"}


@router.get("/{repo_id}/scan", response_model=ScanStatusResponse, include_in_schema=False)
@router.get(
    "/{repo_id}/index",
    response_model=ScanStatusResponse,
    summary="Latest indexing status",
)
def get_scan_status(
    repo_id: int,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return {"run": repo_service.latest_scan(connection, repo_id)}


@router.get("/{repo_id}/tree", response_model=TreeResponse, summary="List one directory level")
def get_tree(
    repo_id: int,
    path: str = Query(default="", max_length=4096, description="Repository-relative directory."),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return repo_service.get_tree(connection, repo_id, path)


@router.get("/{repo_id}/file", response_model=FileContentResponse, summary="Read a source file")
def get_file(
    repo_id: int,
    request: Request,
    path: str = Query(min_length=1, max_length=4096, description="Repository-relative file path."),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    repository = repo_service.get_repository_row(connection, repo_id)
    file_row = repo_service.get_file_row(connection, repo_id, path)
    return repo_service.read_file(request.app.state.settings, repository, file_row)


@router.get("/{repo_id}/search", response_model=SearchResponse, summary="Search files by name or path")
def search_files(
    repo_id: int,
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    results = repo_service.search_files(connection, repo_id, q, limit)
    return {"query": q, "total": len(results), "results": results}
