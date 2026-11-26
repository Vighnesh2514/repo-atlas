"""Deterministic, network-free mock provider for tests and local demos."""

from __future__ import annotations

from dataclasses import dataclass

from app.ai.providers.base import (
    PROVIDER_ERROR_CODES,
    CompletionRequest,
    CompletionResponse,
    ProviderError,
    ProviderInfo,
    TokenUsage,
)


@dataclass(frozen=True, slots=True)
class MockReply:
    text: str = "Mock response."
    usage: TokenUsage | None = None
    finish_reason: str | None = "stop"
    error_code: str | None = None
    retry_after_seconds: float | None = None

    def __post_init__(self) -> None:
        if self.error_code is not None:
            if self.error_code not in PROVIDER_ERROR_CODES:
                raise ValueError(f"Unknown mock provider error: {self.error_code!r}")
        elif not self.text.strip():
            raise ValueError("A successful mock reply requires non-empty text.")


class MockProvider:
    """Returns queued deterministic replies; never opens a socket."""

    name = "mock"

    def __init__(
        self,
        *,
        model: str = "mock",
        replies: list[MockReply] | None = None,
        default_reply: MockReply | None = None,
    ) -> None:
        self.model = model or "mock"
        self._replies = list(replies or [])
        self._default_reply = default_reply or MockReply()
        self.calls: list[CompletionRequest] = []

    @property
    def provider_info(self) -> ProviderInfo:
        return ProviderInfo(name=self.name, model=self.model, local=True)

    def complete(self, request: CompletionRequest) -> CompletionResponse:
        if request.model != self.model:
            raise ProviderError(
                "provider_configuration_error",
                "The request model does not match the mock provider model.",
            )
        self.calls.append(request)
        reply = self._replies.pop(0) if self._replies else self._default_reply
        if reply.error_code is not None:
            raise ProviderError(
                reply.error_code,
                "The mock provider simulated a provider failure.",
                retry_after_seconds=reply.retry_after_seconds,
            )
        return CompletionResponse(
            text=reply.text,
            provider=self.provider_info,
            usage=reply.usage,
            finish_reason=reply.finish_reason,
        )
