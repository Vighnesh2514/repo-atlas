"""Health and identity endpoint.

Deliberately returns only public service identity. Paths, configuration and
environment details must never appear in a response.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

router = APIRouter(tags=["system"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = Field(default="ok", description="Service liveness marker.")
    service: str = Field(description="Stable service identifier.", examples=["repo-atlas-api"])
    version: str = Field(description="API version.", examples=["0.1.0"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Liveness and identity check",
    operation_id="getHealth",
)
def get_health(request: Request) -> HealthResponse:
    settings = request.app.state.settings
    return HealthResponse(status="ok", service=settings.app_name, version=settings.app_version)
