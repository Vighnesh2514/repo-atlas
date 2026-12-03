"""Test discovery, test coverage mapping, test impact and change-risk endpoints."""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.analysis.test_impact import (
    catalog_payload,
    get_test_catalog,
    git_test_impact,
    impact_for_functions,
    test_detail,
    test_payload,
)
from app.core.errors import AppError
from app.db.session import get_db
from app.git.repository import inspect_repository, require_exact_repository
from app.git.runner import GitRunner
from app.services.repos import ensure_current_generation, get_repository_row

router = APIRouter(prefix="/repos", tags=["test-impact"])

_MAX_TESTS = 500
_MAX_DEPTH = 6


class TestResponse(BaseModel):
    id: str
    file_id: int
    path: str
    name: str
    qualname: str
    framework: str
    confidence: str
    reason: str
    start_line: int
    end_line: int
    parent: str | None
    discovery: str
    direct_function_count: int
    function_count: int
    unresolved_calls: int


class FunctionResponse(BaseModel):
    id: int
    file_id: int
    file_path: str
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int
    is_exported: bool
    visibility: str | None
    is_test_file: bool


class FunctionRelationResponse(FunctionResponse):
    depth: int
    direct: bool
    chain: list[str]
    call_sites: list[dict[str, Any]]


class TestRelationResponse(TestResponse):
    depth: int
    direct: bool
    chain: list[str]
    call_sites: list[dict[str, Any]]
    affected_by: list[str] = Field(default_factory=list)
    minimum_depth: int | None = None


class TestListResponse(BaseModel):
    repo_id: int
    generation: int
    total: int
    limit: int
    offset: int
    truncated: bool
    tests: list[TestResponse]


class TestDetailResponse(BaseModel):
    repo_id: int
    generation: int
    test: TestResponse
    functions: list[FunctionRelationResponse]


class FunctionTestsResponse(BaseModel):
    repo_id: int
    generation: int
    function: FunctionResponse
    total: int
    limit: int
    offset: int
    risk: dict[str, Any]
    tests: list[TestRelationResponse]


class RiskResponse(BaseModel):
    level: str
    factors: list[str]
    explanation: str
    direct_test_count: int
    affected_test_count: int
    covered: bool


class FunctionImpactItem(BaseModel):
    function: FunctionResponse
    risk: RiskResponse
    impact: dict[str, Any]


class TestImpactResponse(BaseModel):
    repo_id: int
    generation: int
    functions: list[FunctionImpactItem]
    tests: list[TestRelationResponse]
    uncovered_functions: list[FunctionResponse]
    summary: dict[str, Any]
    limitations: list[str]


class GitChangedFunctionResponse(BaseModel):
    path: str
    change: str
    name: str
    qualname: str
    start_line: int
    end_line: int
    symbol_id: int | None
    risk: RiskResponse
    affected_test_ids: list[str] = Field(default_factory=list)


class GitTestImpactResponse(BaseModel):
    repo_id: int
    generation: int
    git: dict[str, Any]
    freshness: dict[str, Any]
    changed_files: list[dict[str, Any]]
    changed_functions: list[GitChangedFunctionResponse]
    functions: list[FunctionImpactItem]
    tests: list[TestRelationResponse]
    uncovered_functions: list[dict[str, Any]]
    summary: dict[str, Any]
    limitations: list[str]


class TestImpactRequest(BaseModel):
    function_ids: list[int] = Field(min_length=1, max_length=50)
    depth: int = Field(default=_MAX_DEPTH, ge=1, le=_MAX_DEPTH)
    generation: int | None = Field(default=None, ge=0)


@router.get(
    "/{repo_id}/tests",
    response_model=TestListResponse,
    summary="List and search discovered tests",
)
def list_tests(
    repo_id: int,
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    framework: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=100, ge=1, le=_MAX_TESTS),
    offset: int = Query(default=0, ge=0),
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    catalog = get_test_catalog(connection, repo_id, request.app.state.settings)
    return catalog_payload(
        catalog, query=q, framework=framework, limit=limit, offset=offset
    )


@router.get(
    "/{repo_id}/tests/git-impact",
    response_model=GitTestImpactResponse,
    summary="Map current Git changes to functions, tests and risk",
)
def get_git_test_impact(
    repo_id: int,
    request: Request,
    generation: int | None = Query(default=None, ge=0),
    depth: int = Query(default=_MAX_DEPTH, ge=1, le=_MAX_DEPTH),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    get_repository_row(connection, repo_id)
    runner = GitRunner(request.app.state.settings)
    context = require_exact_repository(inspect_repository(connection, repo_id, runner))
    return git_test_impact(
        connection,
        repo_id,
        context,
        runner,
        request.app.state.settings,
        depth=depth,
    )


@router.post(
    "/{repo_id}/tests/impact",
    response_model=TestImpactResponse,
    summary="Test impact for one or more changed functions",
)
def post_test_impact(
    repo_id: int,
    payload: TestImpactRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, payload.generation)
    result = impact_for_functions(
        connection,
        repo_id,
        payload.function_ids,
        request.app.state.settings,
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
    "/{repo_id}/tests/{test_id}",
    response_model=TestDetailResponse,
    summary="Test details and the functions it potentially exercises",
)
def get_test(
    repo_id: int,
    test_id: str,
    request: Request,
    generation: int | None = Query(default=None, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    catalog = get_test_catalog(connection, repo_id, request.app.state.settings)
    return test_detail(catalog, test_id)


@router.get(
    "/{repo_id}/functions/{symbol_id}/tests",
    response_model=FunctionTestsResponse,
    summary="Tests that potentially exercise a function",
)
def get_function_tests(
    repo_id: int,
    symbol_id: int,
    request: Request,
    generation: int | None = Query(default=None, ge=0),
    depth: int = Query(default=_MAX_DEPTH, ge=1, le=_MAX_DEPTH),
    limit: int = Query(default=100, ge=1, le=_MAX_TESTS),
    offset: int = Query(default=0, ge=0),
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    ensure_current_generation(connection, repo_id, generation)
    result = impact_for_functions(
        connection,
        repo_id,
        [symbol_id],
        request.app.state.settings,
        depth=depth,
    )
    if not result["functions"]:
        raise AppError(
            "Function not found.", code="function_not_found", status_code=404
        )
    entry = result["functions"][0]
    catalog = get_test_catalog(connection, repo_id, request.app.state.settings, depth=depth)
    page = catalog.function_tests.get(symbol_id, [])[offset : offset + limit]
    return {
        "repo_id": repo_id,
        "generation": result["generation"],
        "function": entry["function"],
        "total": len(catalog.function_tests.get(symbol_id, [])),
        "limit": limit,
        "offset": offset,
        "risk": entry["risk"],
        "tests": [
            {
                **test_payload(catalog.by_id[test_id]),
                "depth": relation.depth,
                "direct": relation.direct,
                "chain": relation.chain,
                "call_sites": relation.call_sites,
            }
            for test_id, relation in page
        ],
    }
