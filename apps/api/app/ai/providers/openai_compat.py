"""OpenAI-compatible chat-completions provider.

Only the common chat-completions shape is supported. Provider-specific fields
never enter or leave the application layer.
"""

from __future__ import annotations

import email.utils
import json
import math
import threading
import time
from datetime import datetime, timezone
from typing import Mapping

from app.ai.config import AIConfig, api_key_is_valid
from app.ai.providers.base import (
    CompletionRequest,
    CompletionResponse,
    ProviderError,
    ProviderFactoryError,
    ProviderInfo,
    TokenUsage,
)
from app.ai.providers.transport import Transport, TransportError, UrllibTransport

RETRY_AFTER_CAP_SECONDS = 2.0
_PROVIDER_SEMAPHORE = threading.BoundedSemaphore(1)


def _completion_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            target = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        seconds = (target - datetime.now(timezone.utc)).total_seconds()
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return seconds


def _usage(payload: object) -> TokenUsage | None:
    if not isinstance(payload, dict):
        return None
    prompt = payload.get("prompt_tokens")
    completion = payload.get("completion_tokens")
    total = payload.get("total_tokens")
    if not all(isinstance(value, int) and value >= 0 for value in (prompt, completion, total)):
        return None
    return TokenUsage(prompt, completion, total)


def _parse_response(
    body: bytes, provider: ProviderInfo
) -> CompletionResponse:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ProviderError(
            "provider_invalid_response", "The provider returned invalid JSON."
        ) from None

    if not isinstance(payload, dict):
        raise ProviderError(
            "provider_invalid_response", "The provider returned an unexpected response."
        )
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ProviderError(
            "provider_invalid_response", "The provider returned no completion choices."
        )
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise ProviderError(
            "provider_invalid_response", "The provider returned no message content."
        )
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ProviderError(
            "provider_invalid_response", "The provider returned empty message content."
        )
    finish_reason = choices[0].get("finish_reason")
    if finish_reason is not None and not isinstance(finish_reason, str):
        finish_reason = None

    try:
        return CompletionResponse(
            text=content,
            provider=provider,
            usage=_usage(payload.get("usage")),
            finish_reason=finish_reason,
        )
    except ValueError:
        raise ProviderError(
            "provider_invalid_response", "The provider response failed validation."
        ) from None


class OpenAICompatibleProvider:
    """Provider adapter for the common OpenAI chat-completions endpoint."""

    name = "openai_compatible"

    def __init__(
        self,
        config: AIConfig,
        *,
        transport: Transport | None = None,
        semaphore: threading.BoundedSemaphore | None = None,
        sleep_fn=time.sleep,
    ) -> None:
        if not config.enabled:
            raise ProviderFactoryError("AI is disabled.")
        if not config.configured or config.provider != self.name:
            raise ProviderFactoryError("The OpenAI-compatible provider is not configured.")
        if not config.base_url:
            raise ProviderFactoryError("A provider base URL is required.")
        if not api_key_is_valid(config.api_key):
            raise ProviderFactoryError("The provider API key contains invalid characters.")

        self._config = config
        self._transport = transport or UrllibTransport()
        self._semaphore = semaphore or _PROVIDER_SEMAPHORE
        self._sleep = sleep_fn
        self._url = _completion_url(config.base_url)

    @property
    def provider_info(self) -> ProviderInfo:
        return ProviderInfo(name=self.name, model=self._config.model, local=self._config.local)

    def complete(self, request: CompletionRequest) -> CompletionResponse:
        if request.model != self._config.model:
            raise ProviderError(
                "provider_configuration_error",
                "The request model does not match the configured provider model.",
            )
        if request.max_output_tokens > self._config.max_output_tokens:
            raise ProviderError(
                "provider_request_rejected",
                "The request exceeds the configured output-token limit.",
            )
        if abs(request.temperature - self._config.temperature) > 1e-9:
            raise ProviderError(
                "provider_request_rejected",
                "The request temperature does not match the configured policy.",
            )
        if not self._semaphore.acquire(blocking=False):
            raise ProviderError(
                "provider_rate_limited",
                "Another provider request is already running.",
                retry_after_seconds=1.0,
            )
        try:
            return self._complete_with_retry(request)
        finally:
            self._semaphore.release()

    def _complete_with_retry(self, request: CompletionRequest) -> CompletionResponse:
        attempts = 0
        while True:
            try:
                response = self._transport.post_json(
                    self._url,
                    self._headers(),
                    self._payload(request),
                    timeout_seconds=self._config.timeout_seconds,
                )
            except TransportError as exc:
                raise self._map_transport_error(exc) from None

            if 200 <= response.status < 300:
                return _parse_response(response.body, self.provider_info)

            if response.status == 429:
                retry_after = _retry_after_seconds(response.headers)
                can_retry = (
                    attempts < self._config.max_retries
                    and retry_after is not None
                    and retry_after <= RETRY_AFTER_CAP_SECONDS
                )
                if can_retry:
                    attempts += 1
                    if retry_after > 0:
                        self._sleep(retry_after)
                    continue
                raise ProviderError(
                    "provider_rate_limited",
                    "The provider rate limit was reached.",
                    retry_after_seconds=retry_after,
                )

            if response.status in {401, 403}:
                raise ProviderError(
                    "provider_authentication_failed",
                    "The provider rejected the configured credentials.",
                )
            if 400 <= response.status < 500:
                raise ProviderError(
                    "provider_request_rejected",
                    "The provider rejected the request.",
                )
            if response.status >= 500:
                raise ProviderError(
                    "provider_unavailable",
                    "The provider is temporarily unavailable.",
                )
            raise ProviderError(
                "provider_invalid_response",
                "The provider returned an unsupported status.",
            )

    def _headers(self) -> dict[str, str]:
        headers = {"User-Agent": "RepoAtlas/0.1"}
        if self._config.api_key:
            headers["Authorization"] = f"Bearer {self._config.api_key}"
        return headers

    def _payload(self, request: CompletionRequest) -> dict[str, object]:
        return {
            "model": request.model,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in request.messages
            ],
            "max_tokens": request.max_output_tokens,
            "temperature": request.temperature,
            "stream": False,
        }

    @staticmethod
    def _map_transport_error(error: TransportError) -> ProviderError:
        if error.code == "timeout":
            return ProviderError("provider_timeout", "The provider request timed out.")
        if error.code in {
            "invalid_content_type",
            "response_too_large",
            "response_headers_too_large",
            "invalid_response",
        }:
            return ProviderError(
                "provider_invalid_response",
                "The provider response was invalid or too large.",
            )
        if error.code in {"invalid_url", "invalid_headers"}:
            return ProviderError(
                "provider_configuration_error",
                "The provider request configuration is invalid.",
            )
        return ProviderError(
            "provider_unavailable", "The provider could not be reached."
        )
