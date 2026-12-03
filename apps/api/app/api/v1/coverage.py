"""Runtime coverage import, summaries, source mapping and coverage-aware impact."""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.analysis.coverage import CoverageError, parse_coverage
from app.core.errors import AppError
from app.db.session import get_db
from app.git.repository import inspect_repository, require_exact_repository
from app.git.runner import GitRunner
from app.services import coverage as coverage_service
from app.services.repos import ensure_current_generation, get_repository_row

router = APIRouter(prefix="/repos", tags=["coverage"])

_MAX_FILES = 500
_MAX_LINES = 20_000


class CoverageReportResponse(BaseModel):
    id: int
    repo_id: int
    format: str
    source_name: str | None
    revision: str | None
    report_timestamp: str | None
    imported_at: str
    index_generation: int
    is_active: bool
    matched_files: int
    unmatched_files: int
    executable_lines: int
    covered_lines: int
    uncovered_lines: int
    branch_covered: int
    branch_total: int
    line_rate: float | None
    summary: dict[str, Any]
    warnings: list[str]
    freshness: dict[str, Any]


class CoverageReportListResponse(BaseModel):
    repo_id: int
    generation: int
    reports: list[CoverageReportResponse]
    active_report_id: int | None


class CoverageSummaryResponse(BaseModel):
    repo_id: int
    generation: int
    report: CoverageReportResponse
    file_records: int
    function_records: int


class CoverageFileResponse(BaseModel):
    id: int
    report_id: int
    file_id: int | None
    path: str
    matched: bool
    status: str
    executable_lines: int
    covered_lines: int
    uncovered_lines: int
    line_rate: float | None
    branch_covered: int
    branch_total: int
    warnings: list[str]


class CoverageFileListResponse(BaseModel):
    repo_id: int
    report_id: int
    total: int
    limit: int
    offset: int
    files: list[CoverageFileResponse]


class CoverageLineResponse(BaseModel):
    line: int
    hits: int | None
    covered: bool


class CoverageFunctionResponse(BaseModel):
    id: int
    symbol_id: int | None
    path: str
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    status: str
    executable_lines: int
    covered_lines: int
    uncovered_lines: int
    line_rate: float | None
    mapping_confidence: str
    warnings: list[str]


class CoverageFileDetailResponse(BaseModel):
    repo_id: int
    report_id: int
    file: CoverageFileResponse
    lines: list[CoverageLineResponse]
    lines_truncated: bool
    functions: list[CoverageFunctionResponse]


class CoverageFunctionDetailResponse(BaseModel):
    repo_id: int
    generation: int
    report: CoverageReportResponse | None
    function: dict[str, Any]
    coverage: dict[str, Any] | None
    coverage_status: str
    static_tests: list[dict[str, Any]]
    limitations: list[str]


class CoverageImpactResponse(BaseModel):
    repo_id: int
    generation: int
    functions: list[dict[str, Any]]
    tests: list[dict[str, Any]]
    uncovered_functions: list[dict[str, Any]]
    summary: dict[str, Any]
    limitations: list[str]
    report: CoverageReportResponse | None


class CoverageGitImpactResponse(CoverageImpactResponse):
    git: dict[str, Any]
    freshness: dict[str, Any]
    changed_files: list[dict[str, Any]]
    changed_functions: list[dict[str, Any]]


class CoveragePreviewResponse(BaseModel):
    repo_id: int
    generation: int
    format: str
    revision: str | None
    report_timestamp: str | None
    summary: dict[str, Any]
    matched_files: list[dict[str, Any]]
    unmatched_files: list[dict[str, Any]]
    truncated: bool
    warnings: list[str]


class CoverageImportRequest(BaseModel):
    format: Literal["auto", "coverage_xml", "cobertura", "lcov"] = "auto"
    content: str = Field(min_length=1, max_length=5_000_000)
    source_name: str | None = Field(default=None, max_length=200)
    revision: str | None = Field(default=None, max_length=200)
    report_timestamp: str | None = Field(default=None, max_length=100)
    generation: int | None = Field(default=None, ge=0)
    confirm: bool = False


class CoverageImpactRequest(BaseModel):
    function_ids: list[int] = Field(min_length=1, max_length=50)
    report_id: int | None = Field(default=None, ge=1)
    depth: int = Field(default=6, ge=1, le=6)
    generation: int | None = Field(default=None, ge=0)


def _parsed(request: CoverageImportRequest):
    try:
        return parse_coverage(request.content, request.format)
    except CoverageError as exc:
        raise AppError(
            exc.message,
            code=exc.code,
            status_code=413 if exc.code == "coverage_report_too_large" else 400,
        ) from exc


@router.post(
    "/{repo_id}/coverage/preview",
    response_model=CoveragePreviewResponse,
    summary="Validate and preview a coverage report without importing it",
)
def preview_coverage_report(
    repo_id: int,
    payload: CoverageImportRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, payload.generation)
    return coverage_service.preview_coverage(
        connection,
        repo_id,
        _parsed(payload),
        request.app.state.settings,
        revision=payload.revision,
    )


@router.post(
    "/{repo_id}/coverage/import",
    response_model=CoverageReportResponse,
    summary="Import an aggregate coverage report",
)
def import_coverage_report(
    repo_id: int,
    payload: CoverageImportRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, payload.generation)
    if not payload.confirm:
        raise AppError(
            "Preview the coverage report and confirm the import.",
            code="coverage_confirmation_required",
            status_code=400,
        )
    parsed = _parsed(payload)
    return coverage_service.import_coverage(
        connection,
        repo_id,
        parsed,
        request.app.state.settings,
        source_name=payload.source_name,
        revision=payload.revision,
        report_timestamp=payload.report_timestamp,
    )


@router.get(
    "/{repo_id}/coverage",
    response_model=CoverageReportListResponse,
    summary="List imported coverage reports",
)
def list_coverage_reports(
    repo_id: int,
    request: Request,
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    return coverage_service.list_reports(
        connection, repo_id, request.app.state.settings
    )


@router.get(
    "/{repo_id}/coverage/summary",
    response_model=CoverageSummaryResponse,
    summary="Active or selected coverage report summary",
)
def get_coverage_summary(
    repo_id: int,
    request: Request,
    report_id: int | None = Query(default=None, ge=1),
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    return coverage_service.summary_payload(
        connection, repo_id, request.app.state.settings, report_id
    )


@router.get(
    "/{repo_id}/coverage/files",
    response_model=CoverageFileListResponse,
    summary="Paged coverage file evidence",
)
def list_coverage_files(
    repo_id: int,
    report_id: int = Query(ge=1),
    q: str | None = Query(default=None, max_length=200),
    status: Literal[
        "matched", "unmatched", "covered", "partial", "uncovered", "no_evidence"
    ]
    | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=_MAX_FILES),
    offset: int = Query(default=0, ge=0),
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    return coverage_service.list_files(
        connection,
        repo_id,
        report_id,
        query=q,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{repo_id}/coverage/files/{file_id}",
    response_model=CoverageFileDetailResponse,
    summary="Line and function coverage for an indexed file",
)
def get_coverage_file(
    repo_id: int,
    file_id: int,
    report_id: int = Query(ge=1),
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    return coverage_service.file_detail(connection, repo_id, report_id, file_id)


@router.get(
    "/{repo_id}/coverage/functions/{symbol_id}",
    response_model=CoverageFunctionDetailResponse,
    summary="Function coverage evidence plus static potential tests",
)
def get_function_coverage(
    repo_id: int,
    symbol_id: int,
    request: Request,
    report_id: int | None = Query(default=None, ge=1),
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    return coverage_service.function_coverage(
        connection, repo_id, symbol_id, request.app.state.settings, report_id
    )


@router.post(
    "/{repo_id}/coverage/impact",
    response_model=CoverageImpactResponse,
    summary="Coverage-aware test impact for one or more functions",
)
def post_coverage_impact(
    repo_id: int,
    payload: CoverageImpactRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, payload.generation)
    result = coverage_service.coverage_impact(
        connection,
        repo_id,
        payload.function_ids,
        request.app.state.settings,
        report_id=payload.report_id,
        depth=payload.depth,
    )
    if not result["functions"]:
        raise AppError(
            "No requested function belongs to this repository.",
            code="function_not_found",
            status_code=404,
        )
    return result


@router.get(
    "/{repo_id}/coverage/git-impact",
    response_model=CoverageGitImpactResponse,
    summary="Coverage-aware test impact for current Git changes",
)
def get_coverage_git_impact(
    repo_id: int,
    request: Request,
    report_id: int | None = Query(default=None, ge=1),
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    get_repository_row(connection, repo_id)
    runner = GitRunner(request.app.state.settings)
    context = require_exact_repository(inspect_repository(connection, repo_id, runner))
    return coverage_service.coverage_git_impact(
        connection,
        repo_id,
        context,
        runner,
        request.app.state.settings,
        report_id=report_id,
    )
