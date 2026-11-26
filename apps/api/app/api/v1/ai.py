"""AI configuration and consent endpoints (Phase 5.3 Stage 1).

Stage 1 intentionally has no provider call, question endpoint, prompt builder or
network transport. These endpoints only expose safe configuration status and
manage per-repository consent.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.ai.config import resolve_ai_config
from app.ai.consent import (
    consent_view,
    grant_consent,
    revoke_consent,
)
from app.core.config import Settings
from app.db.session import get_db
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
