"""Context preparation endpoint (Phase 5.2).

This endpoint builds deterministic, validated evidence for a future assistant. It
does not call a model, a provider, or the network.
"""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.db.session import get_db, get_snapshot_db
from app.services import context as context_service

router = APIRouter(prefix="/repos", tags=["context"])

SearchType = Literal["auto", "all", "filename", "path", "symbol", "code"]
Completeness = Literal["complete", "partial", "insufficient", "empty"]


class ContextBudgetRequest(BaseModel):
    max_items: int = Field(default=context_service.DEFAULT_MAX_ITEMS, ge=1, le=50)
    max_characters: int = Field(
        default=context_service.DEFAULT_MAX_CHARACTERS, ge=100, le=200_000
    )
    max_estimated_tokens: int = Field(
        default=context_service.DEFAULT_MAX_TOKENS, ge=50, le=50_000
    )
    max_lines_per_item: int = Field(
        default=context_service.DEFAULT_MAX_LINES_PER_ITEM, ge=1, le=500
    )


class ContextRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    search_type: SearchType = "all"
    language: str | None = Field(default=None, max_length=40)
    directory: str | None = Field(default=None, max_length=4096)
    context_budget: ContextBudgetRequest | None = None
    expected_generation: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Optional generation guard. When supplied and different from the "
            "repository's current generation, no evidence is selected and the "
            "items are reported as stale."
        ),
    )


class RankingComponents(BaseModel):
    base_score: float
    query_coverage: float
    type_priority: float
    exact_bonus: float
    dependency_bonus: float


class RankingModel(BaseModel):
    score: float
    reason: str
    components: RankingComponents
    matched_terms: list[str]
    query_term_count: int


class ValidationModel(BaseModel):
    status: str
    reason: str
    index_generation: int | None = None


class FreshnessModel(BaseModel):
    status: str
    indexed_content_hash: str | None
    current_content_hash: str | None
    size_bytes: int
    mtime_ns: int


class EvidenceResponse(BaseModel):
    id: str
    repo_id: int
    file_id: int
    path: str
    name: str
    language: str | None
    evidence_type: str
    symbol_name: str | None
    symbol_qualname: str | None
    start_line: int
    end_line: int
    merged_chunks: int
    snippet: str
    character_count: int
    estimated_tokens: int
    truncated: bool
    truncation_reason: str | None
    retrieval_method: str
    ranking: RankingModel
    validation: ValidationModel
    freshness: FreshnessModel
    content_hash: str | None
    index_generation: int


class ExcludedEvidenceResponse(BaseModel):
    id: str
    repo_id: int
    file_id: int
    path: str
    name: str
    language: str | None
    evidence_type: str
    symbol_name: str | None
    symbol_qualname: str | None
    start_line: int
    end_line: int
    merged_chunks: int
    retrieval_method: str
    ranking: RankingModel
    exclusion_reason: str
    validation: ValidationModel | None
    index_generation: int


class SearchMetaResponse(BaseModel):
    type: str
    language: str | None
    directory: str | None
    candidate_count: int
    hit_limit_reached: bool
    expanded_terms: list[str]
    subquery_count: int


class BudgetResponse(BaseModel):
    max_items: int
    max_characters: int
    max_estimated_tokens: int
    max_lines_per_item: int


class ContextResponse(BaseModel):
    repo_id: int
    question: str
    generation: int
    index_generation: int
    search: SearchMetaResponse
    budget: BudgetResponse
    selected_evidence: list[EvidenceResponse]
    excluded_evidence: list[ExcludedEvidenceResponse]
    evidence_count: int
    excluded_count: int
    character_count: int
    estimated_tokens: int
    completeness: Completeness
    validation_summary: dict[str, int]
    warnings: list[str]


@router.post(
    "/{repo_id}/context",
    response_model=ContextResponse,
    summary="Prepare ranked, validated context evidence for a question",
)
def prepare_context(
    repo_id: int,
    payload: ContextRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_snapshot_db),
) -> dict[str, object]:
    budget = (
        context_service.ContextBudget(**payload.context_budget.model_dump())
        if payload.context_budget is not None
        else None
    )
    return context_service.build_context(
        connection,
        repo_id,
        request.app.state.settings,
        question=payload.question,
        search_type=payload.search_type,
        language=payload.language,
        directory=payload.directory,
        budget=budget,
        expected_generation=payload.expected_generation,
    )
