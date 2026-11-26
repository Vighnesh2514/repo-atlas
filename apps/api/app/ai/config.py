"""AI configuration validation and provider-configuration fingerprinting.

Stage 1 deliberately does not create or call a provider. It only decides whether
the environment configuration is usable, reports safe configuration status and
provides the stable fingerprint that consent is bound to.

The API key is never included in the fingerprint, status payload or errors.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from urllib.parse import urlparse

from app.core.config import Settings

SUPPORTED_PROVIDERS = frozenset({"mock", "openai_compatible"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


@dataclass(frozen=True, slots=True)
class AIConfig:
    environment: str
    enabled: bool
    provider: str
    model: str
    base_url: str | None
    api_key: str | None = field(repr=False)
    timeout_seconds: int
    max_context_tokens: int
    max_output_tokens: int
    temperature: float
    max_retries: int
    local: bool
    configured: bool
    error: str | None
    fingerprint: str

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() in {"prod", "production"}

    def limits(self) -> dict[str, int | float]:
        return {
            "context_tokens": self.max_context_tokens,
            "output_tokens": self.max_output_tokens,
            "timeout_seconds": self.timeout_seconds,
            "max_retries": self.max_retries,
            "temperature": self.temperature,
        }


def _is_loopback(hostname: str | None) -> bool:
    return bool(hostname) and hostname.casefold() in _LOOPBACK_HOSTS


def api_key_is_valid(value: str | None) -> bool:
    """API keys must be safe HTTP header values.

    Control characters (including CR/LF) are rejected. Normal printable
    provider keys are unaffected.
    """
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    return all(32 <= ord(char) <= 126 for char in value)


def _normalise_base_url(raw: str) -> tuple[str | None, bool, str | None]:
    value = raw.strip().rstrip("/")
    if not value:
        return None, False, "base_url_required"

    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None, False, "invalid_base_url"
    if parsed.username or parsed.password:
        return None, False, "credentials_in_base_url"
    if parsed.query or parsed.fragment:
        return None, False, "invalid_base_url"

    local = _is_loopback(parsed.hostname)
    if parsed.scheme == "http" and not local:
        return value, local, "insecure_remote_endpoint"
    return value, local, None


def _fingerprint(
    *,
    provider: str,
    model: str,
    base_url: str | None,
    timeout_seconds: int,
    max_context_tokens: int,
    max_output_tokens: int,
    temperature: float,
    max_retries: int,
) -> str:
    payload = {
        "version": 1,
        "provider": provider,
        "model": model,
        "base_url": base_url or "",
        "timeout_seconds": timeout_seconds,
        "max_context_tokens": max_context_tokens,
        "max_output_tokens": max_output_tokens,
        "temperature": temperature,
        "max_retries": max_retries,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def resolve_ai_config(settings: Settings) -> AIConfig:
    """Validate the environment configuration without touching the network."""
    provider = (settings.ai_provider or "none").strip().lower()
    model = (settings.ai_model or "").strip()
    base_url: str | None = None
    local = provider == "mock"
    error: str | None = None

    if settings.ai_enabled:
        if provider == "none":
            error = "provider_not_configured"
        elif provider not in SUPPORTED_PROVIDERS:
            error = "unsupported_provider"
        elif provider == "mock":
            if settings.is_production:
                error = "mock_provider_not_allowed"
            model = model or "mock"
        elif provider == "openai_compatible":
            if not model:
                error = "model_required"
            else:
                base_url, local, url_error = _normalise_base_url(settings.ai_base_url)
                if url_error:
                    error = url_error
                elif not local and not settings.ai_api_key:
                    error = "api_key_required"
    else:
        # A disabled configuration is intentionally not reported as broken.
        model = model or ""
        base_url, _, _ = _normalise_base_url(settings.ai_base_url)

    if error is None and not api_key_is_valid(settings.ai_api_key):
        error = "invalid_api_key"

    fingerprint = _fingerprint(
        provider=provider,
        model=model,
        base_url=base_url,
        timeout_seconds=settings.ai_timeout_seconds,
        max_context_tokens=settings.ai_max_context_tokens,
        max_output_tokens=settings.ai_max_output_tokens,
        temperature=settings.ai_temperature,
        max_retries=settings.ai_max_retries,
    )

    return AIConfig(
        environment=settings.environment,
        enabled=settings.ai_enabled,
        provider=provider,
        model=model,
        base_url=base_url,
        api_key=settings.ai_api_key,
        timeout_seconds=settings.ai_timeout_seconds,
        max_context_tokens=settings.ai_max_context_tokens,
        max_output_tokens=settings.ai_max_output_tokens,
        temperature=settings.ai_temperature,
        max_retries=settings.ai_max_retries,
        local=local,
        configured=settings.ai_enabled and error is None,
        error=error,
        fingerprint=fingerprint,
    )
