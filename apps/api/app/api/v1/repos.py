"""Repository, tree, file, search and scan endpoints."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from app.core.errors import AppError
from app.db.session import get_db
from app.indexer.cancellation import CancellationOutcome
from app.indexer.service import (
    request_cancellation,
    scan_progress_payload,
    start_scan,
)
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


class ScanCancelRequest(BaseModel):
    run_id: int = Field(
        ge=1,
        description="Run id of the scan to cancel, from the scan start or status response.",
    )


class ScanCancelResponse(BaseModel):
    status: Literal["cancelling"]
    repo_id: int
    run_id: int


class ScanProgressResponse(BaseModel):
    repo_id: int
    run_id: int
    status: str
    phase: str
    phase_label: str
    started_at: str | None
    elapsed_seconds: float | None
    files_discovered: int | None = None
    files_hashed: int | None = None
    files_staged: int | None = None
    files_parsed: int | None = None
    files_parse_failed: int | None = None
    symbols_extracted: int | None = None
    imports_extracted: int | None = None
    dependencies_resolved: int | None = None
    cancellation_requested: bool = False
    publication_started: bool = False
    error_code: str | None = None
    error_message: str | None = None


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
    run_id = start_scan(
        repo_id,
        request.app.state.settings,
        test_delay_ms=_test_scan_delay_ms(request),
    )
    return {"run_id": run_id, "status": "queued"}


def _test_scan_delay_ms(request: Request) -> int:
    """Browser-E2E-only pause request; ignored outside the test environment."""
    if request.app.state.settings.environment != "test":
        return 0
    raw = request.query_params.get("test_delay_ms") or request.headers.get(
        "x-repoatlas-test-scan-delay-ms"
    )
    if not raw:
        return 0
    try:
        return max(0, min(15_000, int(raw)))
    except ValueError:
        return 0


@router.post(
    "/{repo_id}/scan/cancel",
    response_model=ScanCancelResponse,
    status_code=202,
    summary="Request cancellation of the active scan",
)
def cancel_repository_scan(
    repo_id: int,
    payload: ScanCancelRequest,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    """Ask the scan identified by ``run_id`` to stop before publication.

    Cancellation is cooperative: the worker stops at its next checkpoint and
    the previously published snapshot is preserved. Once publication has
    started it cannot be interrupted, so a late request is rejected and the
    committed result stands. The run identity is validated atomically with the
    token lookup inside ``request_cancellation``, so a delayed request for an
    older scan can never cancel a newer one.
    """
    repo_service.get_repository(connection, repo_id)
    outcome = request_cancellation(repo_id, payload.run_id)

    if outcome is CancellationOutcome.ACCEPTED:
        return {"status": "cancelling", "repo_id": repo_id, "run_id": payload.run_id}
    if outcome is CancellationOutcome.TOO_LATE:
        raise AppError(
            "Publication has started; the scan will finish atomically.",
            code="scan_cancellation_too_late",
            status_code=409,
        )
    if outcome is CancellationOutcome.STALE_RUN:
        raise AppError(
            "That scan is no longer the active scan for this repository.",
            code="stale_scan_run",
            status_code=409,
        )

    # The repository may have been deleted between the check and the request.
    repo_service.get_repository(connection, repo_id)
    raise AppError(
        "No active scan to cancel.",
        code="no_active_scan",
        status_code=409,
    )


@router.get(
    "/{repo_id}/scan/progress",
    response_model=ScanProgressResponse,
    summary="Live scan progress",
)
def get_repository_scan_progress(
    repo_id: int,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    repo_service.get_repository(connection, repo_id)
    payload = scan_progress_payload(connection, repo_id)
    if payload is None:
        raise AppError(
            "No scan has been started for this repository.",
            code="scan_not_found",
            status_code=404,
        )
    return payload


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
