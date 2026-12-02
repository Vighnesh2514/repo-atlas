"""AI configuration, consent, preview and question-answering endpoints."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.ai.config import resolve_ai_config
from app.ai.consent import (
    consent_view,
    grant_consent,
    revoke_consent,
)
from app.ai.service import ask_question, preview_request
from app.api.v1.context import EvidenceResponse, ExcludedEvidenceResponse
from app.core.config import Settings
from app.db.session import get_db, get_snapshot_db
from app.services.repos import get_repository_row

router = APIRouter(prefix="/repos", tags=["ai"])


class AILimitsResponse(BaseModel):
    context_tokens: int
    output_tokens: int
    timeout_seconds: int
    max_retries: int
    temperature: float


class AIStatusResponse(BaseModel):
    enabled: bool
    configured: bool
    provider: str
    model: str | None
    local: bool
    config_error: str | None
    consent_required: bool
    consented: bool
    consent_current: bool
    consented_at: str | None
    consented_provider: str | None
    consented_model: str | None
    config_fingerprint: str
    limits: AILimitsResponse


class ConsentRequest(BaseModel):
    config_fingerprint: str = Field(
        min_length=1,
        max_length=80,
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Fingerprint returned by the AI status/preview endpoint.",
    )
    acknowledge_source_transmission: bool = Field(
        description="The user explicitly acknowledges that repository source will be sent."
    )


class HistoryMessageRequest(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2_000)


class AIRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1_000)
    history: list[HistoryMessageRequest] = Field(default_factory=list, max_length=6)
    language: str | None = Field(default=None, max_length=40)
    directory: str | None = Field(default=None, max_length=4096)


class AIAskRequest(AIRequest):
    preview_hash: str | None = Field(
        default=None,
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Optional preview hash; when supplied it must match the rebuilt prompt.",
    )


class AIProviderResponse(BaseModel):
    name: str
    model: str | None
    local: bool


class AIConsentPreviewResponse(BaseModel):
    required: bool
    consented: bool
    current: bool
    consented_at: str | None
    config_fingerprint: str


class AIContextStatsResponse(BaseModel):
    generation: int
    evidence_count: int
    estimated_tokens: int
    completeness: str
    warnings: list[str]


class AIPromptMessageResponse(BaseModel):
    role: str
    content: str


class AIIntentResponse(BaseModel):
    name: str
    reason: str


class AIPreviewResponse(BaseModel):
    repo_id: int
    question: str
    intent: AIIntentResponse
    can_send: bool
    blocking_reasons: list[str]
    provider: AIProviderResponse
    consent: AIConsentPreviewResponse
    evidence: list[EvidenceResponse]
    excluded_evidence: list[ExcludedEvidenceResponse]
    context: AIContextStatsResponse
    messages: list[AIPromptMessageResponse]
    estimated_prompt_tokens: int
    max_context_tokens: int
    max_output_tokens: int
    payload_hash: str
    structural_facts: list[str]
    limitations: list[str]
    warnings: list[str]


class AICitationResponse(BaseModel):
    evidence_id: str
    path: str
    start_line: int
    end_line: int
    language: str | None
    evidence_type: str | None
    symbol: str | None


class AIClaimResponse(BaseModel):
    text: str
    support: Literal["supported", "inferred"]
    evidence_ids: list[str]
    citations: list[AICitationResponse]


class AIConfidenceResponse(BaseModel):
    label: Literal["high", "medium", "low", "insufficient"]
    reason: str


class AIAnswerResponse(BaseModel):
    direct_answer: str
    explanation: str | None
    claims: list[AIClaimResponse]
    confidence: AIConfidenceResponse
    missing_evidence: str | None


class AIUsageResponse(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated: bool


class AIAskResponse(BaseModel):
    repo_id: int
    question: str
    intent: AIIntentResponse
    status: Literal["answered", "insufficient_evidence"]
    generation: int
    answer: AIAnswerResponse
    citations: list[AICitationResponse]
    evidence_ids: list[str]
    context: AIContextStatsResponse
    limitations: list[str]
    warnings: list[str]
    provider: AIProviderResponse | None
    usage: AIUsageResponse | None
    preview_hash: str


def _history_dicts(history: list[HistoryMessageRequest]) -> list[dict[str, str]]:
    return [{"role": item.role, "content": item.content} for item in history]


def _status(
    connection: sqlite3.Connection, repo_id: int, settings: Settings
) -> dict[str, object]:
    get_repository_row(connection, repo_id)
    config = resolve_ai_config(settings)
    consent = consent_view(connection, repo_id, config)
    return {
        "enabled": config.enabled,
        "configured": config.configured,
        "provider": config.provider,
        "model": config.model or None,
        "local": config.local,
        "config_error": config.error,
        "consent_required": consent["consent_required"],
        "consented": consent["consented"],
        "consent_current": consent["consent_current"],
        "consented_at": consent["consented_at"],
        "consented_provider": consent["consented_provider"],
        "consented_model": consent["consented_model"],
        "config_fingerprint": consent["config_fingerprint"],
        "limits": config.limits(),
    }


@router.get(
    "/{repo_id}/ai/status",
    response_model=AIStatusResponse,
    summary="AI configuration and consent status",
)
def get_ai_status(
    repo_id: int,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return _status(connection, repo_id, request.app.state.settings)


@router.post(
    "/{repo_id}/ai/consent",
    response_model=AIStatusResponse,
    summary="Grant per-repository AI source-transmission consent",
)
def post_ai_consent(
    repo_id: int,
    payload: ConsentRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    config = resolve_ai_config(request.app.state.settings)
    grant_consent(
        connection,
        repo_id,
        config=config,
        config_fingerprint=payload.config_fingerprint,
        acknowledge_source_transmission=payload.acknowledge_source_transmission,
    )
    return _status(connection, repo_id, request.app.state.settings)


@router.delete(
    "/{repo_id}/ai/consent",
    response_model=AIStatusResponse,
    summary="Revoke per-repository AI consent",
)
def delete_ai_consent(
    repo_id: int,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    revoke_consent(connection, repo_id)
    return _status(connection, repo_id, request.app.state.settings)


@router.post(
    "/{repo_id}/ai/preview",
    response_model=AIPreviewResponse,
    summary="Preview evidence and the exact provider prompt without transmission",
)
def preview_ai_request(
    repo_id: int,
    payload: AIRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_snapshot_db),
) -> dict[str, object]:
    return preview_request(
        connection,
        repo_id,
        request.app.state.settings,
        question=payload.question,
        history=_history_dicts(payload.history),
        language=payload.language,
        directory=payload.directory,
    )


@router.post(
    "/{repo_id}/ai/ask",
    response_model=AIAskResponse,
    summary="Ask a grounded question about the selected repository",
)
def ask_ai_question(
    repo_id: int,
    payload: AIAskRequest,
    request: Request,
    connection: sqlite3.Connection = Depends(get_db),
) -> dict[str, object]:
    return ask_question(
        connection,
        repo_id,
        request.app.state.settings,
        question=payload.question,
        history=_history_dicts(payload.history),
        language=payload.language,
        directory=payload.directory,
        preview_hash=payload.preview_hash,
    )
