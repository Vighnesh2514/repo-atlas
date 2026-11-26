"""Provider-neutral LLM request, response and error contracts.

The application layer only sees these normalized models. Provider-specific JSON,
headers, status text and error bodies never leave the provider adapter.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ProviderRole = Literal["system", "user", "assistant"]

MAX_MODEL_CHARS = 200
MAX_MESSAGE_CHARS = 200_000
MAX_TOTAL_MESSAGE_CHARS = 400_000
MAX_MESSAGES = 64
MAX_OUTPUT_TOKENS = 4_096
MIN_OUTPUT_TOKENS = 1

PROVIDER_ERROR_CODES = frozenset(
    {
        "provider_timeout",
        "provider_rate_limited",
        "provider_authentication_failed",
        "provider_unavailable",
        "provider_invalid_response",
        "provider_request_rejected",
        "provider_configuration_error",
    }
)


@dataclass(frozen=True, slots=True)
class ProviderMessage:
    role: ProviderRole
    content: str

    def __post_init__(self) -> None:
        if self.role not in {"system", "user", "assistant"}:
            raise ValueError(f"Unsupported provider message role: {self.role!r}")
        if not isinstance(self.content, str) or not self.content.strip():
            raise ValueError("Provider message content must be a non-empty string.")
        if len(self.content) > MAX_MESSAGE_CHARS:
            raise ValueError(
                f"Provider message content exceeds {MAX_MESSAGE_CHARS} characters."
            )


@dataclass(frozen=True, slots=True)
class CompletionRequest:
    model: str
    messages: tuple[ProviderMessage, ...]
    max_output_tokens: int
    temperature: float

    def __post_init__(self) -> None:
        model = self.model.strip() if isinstance(self.model, str) else ""
        if not model:
            raise ValueError("A provider model is required.")
        if len(model) > MAX_MODEL_CHARS:
            raise ValueError(f"Model id exceeds {MAX_MODEL_CHARS} characters.")
        object.__setattr__(self, "model", model)
        if not isinstance(self.messages, (tuple, list)):
            raise ValueError("messages must be a sequence of ProviderMessage objects.")
        if not 1 <= len(self.messages) <= MAX_MESSAGES:
            raise ValueError(f"Expected 1–{MAX_MESSAGES} provider messages.")
        if not all(isinstance(message, ProviderMessage) for message in self.messages):
            raise ValueError("Every provider message must be a ProviderMessage object.")
        object.__setattr__(self, "messages", tuple(self.messages))
        if not any(message.role == "user" for message in self.messages):
            raise ValueError("At least one user message is required.")
        if sum(len(message.content) for message in self.messages) > MAX_TOTAL_MESSAGE_CHARS:
            raise ValueError(
                f"Total message content exceeds {MAX_TOTAL_MESSAGE_CHARS} characters."
            )
        if (
            not isinstance(self.max_output_tokens, int)
            or isinstance(self.max_output_tokens, bool)
        ):
            raise ValueError("max_output_tokens must be an integer.")
        if not MIN_OUTPUT_TOKENS <= self.max_output_tokens <= MAX_OUTPUT_TOKENS:
            raise ValueError(
                f"max_output_tokens must be between {MIN_OUTPUT_TOKENS} and "
                f"{MAX_OUTPUT_TOKENS}."
            )
        if (
            not isinstance(self.temperature, (int, float))
            or isinstance(self.temperature, bool)
        ):
            raise ValueError("temperature must be a number.")
        if not 0.0 <= self.temperature <= 1.0:
            raise ValueError("temperature must be between 0.0 and 1.0.")

    @classmethod
    def single_turn(
        cls,
        *,
        model: str,
        system_instructions: str | None,
        user_content: str,
        max_output_tokens: int,
        temperature: float,
    ) -> "CompletionRequest":
        messages: list[ProviderMessage] = []
        if system_instructions:
            messages.append(ProviderMessage("system", system_instructions))
        messages.append(ProviderMessage("user", user_content))
        return cls(
            model=model,
            messages=tuple(messages),
            max_output_tokens=max_output_tokens,
            temperature=temperature,
        )


@dataclass(frozen=True, slots=True)
class TokenUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int

    def __post_init__(self) -> None:
        for name, value in (
            ("prompt_tokens", self.prompt_tokens),
            ("completion_tokens", self.completion_tokens),
            ("total_tokens", self.total_tokens),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer.")


@dataclass(frozen=True, slots=True)
class ProviderInfo:
    name: str
    model: str
    local: bool


@dataclass(frozen=True, slots=True)
class CompletionResponse:
    text: str
    provider: ProviderInfo
    usage: TokenUsage | None = None
    finish_reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("Provider response text must be non-empty.")


class ProviderError(Exception):
    """A normalized provider failure safe to map to an API error envelope."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        if code not in PROVIDER_ERROR_CODES:
            raise ValueError(f"Unknown provider error code: {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after_seconds = retry_after_seconds


class ProviderFactoryError(ProviderError):
    def __init__(self, message: str) -> None:
        super().__init__("provider_configuration_error", message)
