"""Provider factory.

The factory is the only supported way to construct a provider from validated AI
configuration. It refuses disabled/misconfigured configuration and refuses the
mock provider in production.
"""

from __future__ import annotations

import threading
import time

from app.ai.config import AIConfig
from app.ai.providers.base import (
    CompletionRequest,
    CompletionResponse,
    ProviderError,
    ProviderFactoryError,
    ProviderInfo,
)
from app.ai.providers.mock import MockProvider, MockReply
from app.ai.providers.openai_compat import OpenAICompatibleProvider
from app.ai.providers.transport import Transport


def create_provider(
    config: AIConfig,
    *,
    transport: Transport | None = None,
    semaphore: threading.BoundedSemaphore | None = None,
    sleep_fn=time.sleep,
) -> OpenAICompatibleProvider | MockProvider:
    """Build a provider from validated startup configuration only."""
    if not config.enabled:
        raise ProviderFactoryError("AI is disabled.")
    if not config.configured:
        raise ProviderFactoryError("AI provider configuration is incomplete.")

    if config.provider == "mock":
        if config.is_production:
            raise ProviderFactoryError("The mock provider is disabled in production.")
        return MockProvider(model=config.model or "mock")

    if config.provider == "openai_compatible":
        return OpenAICompatibleProvider(
            config,
            transport=transport,
            semaphore=semaphore,
            sleep_fn=sleep_fn,
        )

    raise ProviderFactoryError("The configured provider is not supported.")


__all__ = [
    "CompletionRequest",
    "CompletionResponse",
    "MockProvider",
    "MockReply",
    "OpenAICompatibleProvider",
    "ProviderError",
    "ProviderFactoryError",
    "ProviderInfo",
    "create_provider",
]
