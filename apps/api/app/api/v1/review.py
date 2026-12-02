"""Grounded AI code review endpoints: status, preview and explicit execution."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, Field

from app.ai.review import execute_review, preview_review, review_status
from app.ai.review_report import export_report
from app.ai.review_report_store import get_report
from app.api.v1.change_impact import FreshnessResponse
from app.db.session import get_db, get_snapshot_db

router = APIRouter(prefix="/repos", tags=["review"])

ReviewScope = Literal["working", "staged", "unstaged"]


class ReviewScopeRequest(BaseModel):
    scope: ReviewScope = Field(default="working")


class ReviewExecuteRequest(ReviewScopeRequest):
    preview_hash: str = Field(
        min_length=1,
        max_length=80,
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Payload hash returned by the review preview endpoint.",
    )


class ReviewLimitsResponse(BaseModel):
    max_changed_files: int
    max_evidence: int
    max_findings: int
    max_direct_dependents: int
    max_tests: int
    max_depth: int


class ReviewStatusReviewResponse(BaseModel):
    can_review: bool
    blocking_reasons: list[str]
    scopes: list[str]
    categories: list[str]
    severities: list[str]
    statuses: list[str]
    confidences: list[str]
    limits: ReviewLimitsResponse


class ReviewStatusAIResponse(BaseModel):
    enabled: bool
    configured: bool
    provider: str
    model: str | None
    local: bool
    config_error: str | None
    limits: dict[str, int | float]


class ReviewStatusConsentResponse(BaseModel):
    required: bool
    consented: bool
    current: bool
    consented_at: str | None
    config_fingerprint: str


class ReviewStatusIndexResponse(BaseModel):
    generation: int
    last_indexed_at: str | None
    status: str


class ReviewStatusResponse(BaseModel):
    repo_id: int
    ai: ReviewStatusAIResponse
    consent: ReviewStatusConsentResponse
    review: ReviewStatusReviewResponse
    index: ReviewStatusIndexResponse


class ReviewProviderResponse(BaseModel):
    name: str
    model: str | None
    local: bool


class ReviewConsentPreviewResponse(BaseModel):
    required: bool
    consented: bool
    current: bool
    consented_at: str | None
    config_fingerprint: str


class ReviewEvidenceResponse(BaseModel):
    id: str
    path: str
    file_id: int | None
    start_line: int
    end_line: int
    language: str | None
    evidence_type: str
    symbol_name: str | None
    revision: str
    relation: str
    snippet: str
    truncated: bool


class ReviewExcludedEvidenceResponse(BaseModel):
    path: str
    reason: str


class ReviewChangedFileResponse(BaseModel):
    path: str
    old_path: str | None
    change_type: str
    staged: bool
    unstaged: bool
    untracked: bool
    binary: bool
    indexed: bool
    symbol_analysis: dict[str, object]


class ReviewChangedSymbolResponse(BaseModel):
    path: str | None
    old_path: str | None
    name: str | None
    qualname: str | None
    kind: str | None
    change: str | None
    start_line: int | None
    end_line: int | None
    ambiguous: bool


class ReviewDependentResponse(BaseModel):
    path: str
    depth: int | None
    direct: bool | None
    confidence: str | None
    relationship: str | None
    dependency_chain: list[str]


class ReviewTestResponse(BaseModel):
    path: str
    evidence: str
    reasons: list[str]
    confidence: str
    direct: bool
    depth: int
    dependency_chain: list[str]


class ReviewChainResponse(BaseModel):
    seed_path: str
    dependent_path: str
    chain: list[str]
    depth: int
    confidence: str
    relationship: str


class ReviewImpactResponse(BaseModel):
    direct_dependents: list[ReviewDependentResponse]
    indirect_dependents: list[ReviewDependentResponse]
    suggested_tests: list[ReviewTestResponse]
    dependency_chains: list[ReviewChainResponse]
    cycle_groups: list[list[str]]


class ReviewPreviewSummaryResponse(BaseModel):
    changed_file_count: int
    changed_symbol_count: int
    evidence_count: int
    direct_dependents: int
    indirect_dependents: int
    suggested_tests: int
    freshness_state: str | None


class ReviewContextResponse(BaseModel):
    generation: int
    evidence_count: int
    estimated_tokens: int
    completeness: str
    freshness_state: str
    content_verified: bool
    warnings: list[str]


class PromptMessageResponse(BaseModel):
    role: str
    content: str


class ReviewPreviewResponse(BaseModel):
    repo_id: int
    scope: str
    git: dict[str, object]
    freshness: FreshnessResponse
    can_send: bool
    blocking_reasons: list[str]
    provider: ReviewProviderResponse
    consent: ReviewConsentPreviewResponse
    evidence: list[ReviewEvidenceResponse]
    excluded_evidence: list[ReviewExcludedEvidenceResponse]
    changed_files: list[ReviewChangedFileResponse]
    changed_symbols: list[ReviewChangedSymbolResponse]
    impact: ReviewImpactResponse
    summary: ReviewPreviewSummaryResponse
    context: ReviewContextResponse
    messages: list[PromptMessageResponse]
    estimated_prompt_tokens: int
    max_context_tokens: int
    max_output_tokens: int
    payload_hash: str
    structural_facts: list[str]
    limitations: list[str]
    warnings: list[str]


class ReviewCitationResponse(BaseModel):
    evidence_id: str
    path: str
    start_line: int
    end_line: int
    revision: str | None
    evidence_type: str | None
    symbol: str | None


class ReviewFindingResponse(BaseModel):
    id: str
    category: str
    severity: str
    confidence: str
    status: str
    title: str
    explanation: str
    why_it_matters: str | None
    remediation: str | None
    path: str | None
    start_line: int | None
    end_line: int | None
    revision: str | None
    evidence_ids: list[str]
    citations: list[ReviewCitationResponse]


class ReviewFindingsSummaryResponse(BaseModel):
    total: int
    by_severity: dict[str, int]
    by_status: dict[str, int]
    by_category: dict[str, int]


class ReviewExecutionSummaryContextResponse(BaseModel):
    changed_file_count: int
    changed_symbol_count: int
    direct_dependents: int
    indirect_dependents: int
    suggested_tests: int


class ReviewUsageResponse(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated: bool


class ReviewExecutionResponse(BaseModel):
    repo_id: int
    generation: int
    scope: str
    status: Literal["reviewed", "no_findings", "insufficient_evidence"]
    findings: list[ReviewFindingResponse]
    citations: list[ReviewCitationResponse]
    warnings: list[str]
    summary: ReviewFindingsSummaryResponse
    missing_context: str | None
    git: dict[str, object]
    freshness: FreshnessResponse
    evidence: list[ReviewEvidenceResponse]
    excluded_evidence: list[ReviewExcludedEvidenceResponse]
    evidence_ids: list[str]
    context: ReviewContextResponse
    summary_context: ReviewExecutionSummaryContextResponse
    limitations: list[str]
    provider: ReviewProviderResponse
    usage: ReviewUsageResponse | None
    preview_hash: str
    max_output_tokens: int
    report_id: str | None


@router.get(
    "/{repo_id}/review/status",
    response_model=ReviewStatusResponse,
    summary="AI code review capabilities and consent status",
)
def get_review_status(
    repo_id: int,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return review_status(connection, repo_id, request.app.state.settings)


@router.post(
    "/{repo_id}/review/preview",
    response_model=ReviewPreviewResponse,
    summary="Preview review evidence and the exact provider payload without transmission",
)
def preview_review_request(
    repo_id: int,
    payload: ReviewScopeRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_snapshot_db),
) -> dict[str, object]:
    return preview_review(
        connection,
        repo_id,
        request.app.state.settings,
        scope=payload.scope,
    )


@router.post(
    "/{repo_id}/review",
    response_model=ReviewExecutionResponse,
    summary="Run an explicitly previewed, consented AI code review",
)
def execute_review_request(
    repo_id: int,
    payload: ReviewExecuteRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return execute_review(
        connection,
        repo_id,
        request.app.state.settings,
        scope=payload.scope,
        preview_hash=payload.preview_hash,
    )


@router.get(
    "/{repo_id}/review/reports/{report_id}",
    summary="Download a validated Markdown or JSON review report",
    response_class=Response,
)
def export_review_report(
    repo_id: int,
    report_id: str = Path(
        min_length=36,
        max_length=36,
        pattern=r"^rep_[a-f0-9]{32}$",
    ),
    format: Literal["markdown", "json"] = Query(default="markdown"),
    connection: sqlite3.Connection = Depends(get_db),
) -> Response:
    record = get_report(repo_id, report_id)
    content, media_type, filename = export_report(connection, record, format)
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
