"""Phase 5.3 Stage 2 provider and factory tests."""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from app.ai.config import resolve_ai_config
from app.ai.providers import (
    MockProvider,
    MockReply,
    OpenAICompatibleProvider,
    ProviderError,
    create_provider,
)
from app.ai.providers.base import (
    CompletionRequest,
    ProviderMessage,
    TokenUsage,
)
from app.ai.providers.openai_compat import _retry_after_seconds
from app.ai.providers.transport import HttpResponse, TransportError
from app.core.config import build_settings


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def post_json(self, url, headers, payload, *, timeout_seconds):
        self.calls.append(
            {
                "url": url,
                "headers": dict(headers),
                "payload": payload,
                "timeout_seconds": timeout_seconds,
            }
        )
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def settings_for(tmp_path: Path, **overrides):
    base = build_settings(
        environment="test",
        log_level="WARNING",
        log_json=False,
        data_dir=tmp_path / "data",
    )
    return replace(base, **overrides)


def remote_config(tmp_path: Path, **overrides):
    settings = settings_for(
        tmp_path,
        ai_enabled=True,
        ai_provider="openai_compatible",
        ai_model="test-model",
        ai_base_url="https://example.invalid/v1",
        ai_api_key="sk-test-secret",
    )
    return resolve_ai_config(replace(settings, **overrides))


def request_for(config, **overrides):
    values = {
        "model": config.model,
        "system_instructions": "You are a test assistant.",
        "user_content": "Explain the test.",
        "max_output_tokens": 128,
        "temperature": 0.1,
    }
    values.update(overrides)
    return CompletionRequest.single_turn(**values)


def completion_payload(
    *, text="Grounded answer.", usage=True, finish_reason="stop"
):
    payload = {
        "choices": [
            {
                "message": {"role": "assistant", "content": text},
                "finish_reason": finish_reason,
            }
        ]
    }
    if usage:
        payload["usage"] = {
            "prompt_tokens": 10,
            "completion_tokens": 4,
            "total_tokens": 14,
        }
    return payload


def json_response(payload, *, status=200, headers=None):
    return HttpResponse(
        status=status,
        headers=headers or {},
        body=json.dumps(payload).encode("utf-8"),
        content_type="application/json",
    )


def test_completion_request_validates_strictly() -> None:
    with pytest.raises(ValueError):
        CompletionRequest(
            model="",
            messages=(ProviderMessage("user", "hello"),),
            max_output_tokens=10,
            temperature=0.1,
        )
    with pytest.raises(ValueError):
        CompletionRequest(
            model="m",
            messages=(ProviderMessage("system", "only system"),),
            max_output_tokens=10,
            temperature=0.1,
        )
    with pytest.raises(ValueError):
        CompletionRequest(
            model="m",
            messages=(ProviderMessage("user", "hello"),),
            max_output_tokens=0,
            temperature=0.1,
        )
    with pytest.raises(ValueError):
        CompletionRequest(
            model="m",
            messages=(ProviderMessage("user", "hello"),),
            max_output_tokens=10,
            temperature=2.0,
        )
    with pytest.raises(ValueError):
        ProviderMessage("tool", "not supported")


def test_completion_request_rejects_invalid_message_objects() -> None:
    with pytest.raises(ValueError):
        CompletionRequest(
            model="m",
            messages=({"role": "user", "content": "dict"},),  # type: ignore[arg-type]
            max_output_tokens=10,
            temperature=0.1,
        )
    with pytest.raises(ValueError):
        CompletionRequest(
            model="m",
            messages=None,  # type: ignore[arg-type]
            max_output_tokens=10,
            temperature=0.1,
        )
    with pytest.raises(ValueError):
        CompletionRequest(
            model="m",
            messages=(ProviderMessage("user", "hello"),),
            max_output_tokens="10",  # type: ignore[arg-type]
            temperature=0.1,
        )
    with pytest.raises(ValueError):
        CompletionRequest(
            model="m",
            messages=(ProviderMessage("user", "hello"),),
            max_output_tokens=True,
            temperature=0.1,
        )
    with pytest.raises(ValueError):
        CompletionRequest(
            model="m",
            messages=(ProviderMessage("user", "hello"),),
            max_output_tokens=10,
            temperature="0.1",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        CompletionRequest(
            model="m",
            messages=(ProviderMessage("user", "hello"),),
            max_output_tokens=10,
            temperature=True,
        )


def test_single_turn_builds_system_and_user_messages() -> None:
    request = CompletionRequest.single_turn(
        model="m",
        system_instructions="system",
        user_content="user",
        max_output_tokens=10,
        temperature=0.0,
    )

    assert [message.role for message in request.messages] == ["system", "user"]
    assert [message.content for message in request.messages] == ["system", "user"]


def test_mock_provider_is_deterministic_and_network_free() -> None:
    provider = MockProvider(model="mock")
    request = CompletionRequest.single_turn(
        model="mock",
        system_instructions=None,
        user_content="hello",
        max_output_tokens=10,
        temperature=0.0,
    )

    first = provider.complete(request)
    second = provider.complete(request)

    assert first.text == "Mock response."
    assert second.text == "Mock response."
    assert first.provider.name == "mock"
    assert provider.calls == [request, request]


def test_mock_provider_supports_queued_replies_and_usage() -> None:
    usage = TokenUsage(3, 4, 7)
    provider = MockProvider(
        replies=[
            MockReply(text="first", usage=usage),
            MockReply(error_code="provider_timeout"),
        ]
    )
    request = CompletionRequest.single_turn(
        model="mock",
        system_instructions=None,
        user_content="hello",
        max_output_tokens=10,
        temperature=0.0,
    )

    response = provider.complete(request)
    assert response.text == "first"
    assert response.usage == usage

    with pytest.raises(ProviderError) as caught:
        provider.complete(request)
    assert caught.value.code == "provider_timeout"


def test_mock_provider_simulates_rate_limit_and_malformed_response() -> None:
    provider = MockProvider(
        replies=[
            MockReply(error_code="provider_rate_limited", retry_after_seconds=1.5),
            MockReply(error_code="provider_invalid_response"),
        ]
    )
    request = CompletionRequest.single_turn(
        model="mock",
        system_instructions=None,
        user_content="hello",
        max_output_tokens=10,
        temperature=0.0,
    )

    with pytest.raises(ProviderError) as rate:
        provider.complete(request)
    assert rate.value.code == "provider_rate_limited"
    assert rate.value.retry_after_seconds == 1.5

    with pytest.raises(ProviderError) as malformed:
        provider.complete(request)
    assert malformed.value.code == "provider_invalid_response"


def test_provider_factory_rejects_missing_configuration(tmp_path: Path) -> None:
    disabled = resolve_ai_config(settings_for(tmp_path))
    with pytest.raises(ProviderError) as disabled_error:
        create_provider(disabled)
    assert disabled_error.value.code == "provider_configuration_error"

    misconfigured = resolve_ai_config(
        settings_for(
            tmp_path,
            ai_enabled=True,
            ai_provider="openai_compatible",
            ai_model="",
        )
    )
    with pytest.raises(ProviderError) as misconfigured_error:
        create_provider(misconfigured)
    assert misconfigured_error.value.code == "provider_configuration_error"


def test_mock_provider_is_rejected_in_production(tmp_path: Path) -> None:
    production = replace(
        settings_for(tmp_path, ai_enabled=True, ai_provider="mock", ai_model="mock"),
        environment="production",
    )
    config = resolve_ai_config(production)
    assert config.configured is False
    assert config.error == "mock_provider_not_allowed"

    with pytest.raises(ProviderError) as caught:
        create_provider(config)
    assert caught.value.code == "provider_configuration_error"

    # Even a manually forced configured AIConfig cannot enable mock in production.
    forced = replace(config, configured=True, error=None)
    assert forced.is_production is True
    with pytest.raises(ProviderError):
        create_provider(forced)

    # The factory has no caller-supplied environment escape hatch.
    with pytest.raises(TypeError):
        create_provider(config, environment="test")  # type: ignore[call-arg]


def test_factory_builds_mock_and_openai_providers(tmp_path: Path) -> None:
    mock = resolve_ai_config(
        settings_for(tmp_path, ai_enabled=True, ai_provider="mock", ai_model="mock")
    )
    assert isinstance(create_provider(mock), MockProvider)

    openai = remote_config(tmp_path)
    transport = FakeTransport([json_response(completion_payload())])
    provider = create_provider(openai, transport=transport)
    assert isinstance(provider, OpenAICompatibleProvider)


def test_openai_request_formatting_and_headers(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    transport = FakeTransport([json_response(completion_payload())])
    provider = create_provider(config, transport=transport)

    response = provider.complete(request_for(config))

    assert response.text == "Grounded answer."
    assert transport.calls
    call = transport.calls[0]
    assert call["url"] == "https://example.invalid/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-test-secret"
    assert call["payload"] == {
        "model": "test-model",
        "messages": [
            {"role": "system", "content": "You are a test assistant."},
            {"role": "user", "content": "Explain the test."},
        ],
        "max_tokens": 128,
        "temperature": 0.1,
        "stream": False,
    }
    assert call["timeout_seconds"] == 30


def test_openai_parses_usage_and_finish_reason(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    transport = FakeTransport([json_response(completion_payload())])
    provider = create_provider(config, transport=transport)

    response = provider.complete(request_for(config))

    assert response.usage == TokenUsage(10, 4, 14)
    assert response.finish_reason == "stop"
    assert response.provider.model == "test-model"
    assert response.provider.local is False


def test_openai_omits_usage_when_not_supplied(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    transport = FakeTransport([json_response(completion_payload(usage=False))])
    provider = create_provider(config, transport=transport)

    assert provider.complete(request_for(config)).usage is None


def test_openai_local_provider_omits_authorization(tmp_path: Path) -> None:
    config = resolve_ai_config(
        settings_for(
            tmp_path,
            ai_enabled=True,
            ai_provider="openai_compatible",
            ai_model="local-model",
            ai_base_url="http://127.0.0.1:11434/v1",
        )
    )
    transport = FakeTransport([json_response(completion_payload())])
    provider = create_provider(config, transport=transport)

    provider.complete(request_for(config))
    assert "Authorization" not in transport.calls[0]["headers"]


def test_openai_rejects_a_different_model(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    transport = FakeTransport([])
    provider = create_provider(config, transport=transport)

    with pytest.raises(ProviderError) as caught:
        provider.complete(request_for(config, model="other-model"))
    assert caught.value.code == "provider_configuration_error"
    assert transport.calls == []


def test_openai_rejects_output_tokens_above_configuration(
    tmp_path: Path,
) -> None:
    config = remote_config(tmp_path, ai_max_output_tokens=64)
    transport = FakeTransport([json_response(completion_payload())])
    provider = create_provider(config, transport=transport)

    with pytest.raises(ProviderError) as caught:
        provider.complete(request_for(config, max_output_tokens=128))

    assert caught.value.code == "provider_request_rejected"
    assert transport.calls == []


def test_retry_after_numeric_validation() -> None:
    assert _retry_after_seconds({"Retry-After": "0"}) == 0.0
    assert _retry_after_seconds({"Retry-After": "1.5"}) == 1.5
    for invalid in ["nan", "NaN", "inf", "-inf", "-1", "-0.1", "", "not-a-date"]:
        assert _retry_after_seconds({"Retry-After": invalid}) is None


def test_retry_after_http_date_validation() -> None:
    future = _retry_after_seconds({"Retry-After": "Wed, 21 Oct 2099 07:28:00 GMT"})
    offset_future = _retry_after_seconds(
        {"Retry-After": "Wed, 21 Oct 2099 07:28:00 +0530"}
    )
    past = _retry_after_seconds({"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"})

    assert future is not None and future > 2.0
    assert offset_future is not None and offset_future > 2.0
    assert past is None


def test_retry_after_http_date_over_cap_is_not_retried(tmp_path: Path) -> None:
    config = remote_config(tmp_path, ai_max_retries=2)
    transport = FakeTransport(
        [
            HttpResponse(
                429,
                {"Retry-After": "Wed, 21 Oct 2099 07:28:00 GMT"},
                b"{}",
                "application/json",
            )
        ]
    )
    sleeps: list[float] = []
    provider = create_provider(
        config, transport=transport, sleep_fn=sleeps.append
    )

    with pytest.raises(ProviderError) as caught:
        provider.complete(request_for(config))

    assert caught.value.code == "provider_rate_limited"
    assert sleeps == []
    assert len(transport.calls) == 1


def test_retry_limit_two_is_enforced(tmp_path: Path) -> None:
    config = remote_config(tmp_path, ai_max_retries=2)
    transport = FakeTransport(
        [
            HttpResponse(429, {"Retry-After": "1"}, b"{}", "application/json"),
            HttpResponse(429, {"Retry-After": "1"}, b"{}", "application/json"),
            json_response(completion_payload()),
        ]
    )
    sleeps: list[float] = []
    provider = create_provider(
        config, transport=transport, sleep_fn=sleeps.append
    )

    response = provider.complete(request_for(config))

    assert response.text == "Grounded answer."
    assert sleeps == [1.0, 1.0]
    assert len(transport.calls) == 3


def test_5xx_and_network_errors_are_not_retried(tmp_path: Path) -> None:
    config = remote_config(tmp_path, ai_max_retries=2)

    for item, expected in (
        (HttpResponse(503, {}, b"{}", "application/json"), "provider_unavailable"),
        (TransportError("network_error", "network"), "provider_unavailable"),
    ):
        transport = FakeTransport([item])
        provider = create_provider(config, transport=transport)
        with pytest.raises(ProviderError) as caught:
            provider.complete(request_for(config))
        assert caught.value.code == expected
        assert len(transport.calls) == 1


def test_openai_rejects_temperature_policy_mismatch(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    transport = FakeTransport([])
    provider = create_provider(config, transport=transport)

    with pytest.raises(ProviderError) as caught:
        provider.complete(request_for(config, temperature=0.5))

    assert caught.value.code == "provider_request_rejected"
    assert transport.calls == []


def test_default_providers_share_the_process_semaphore(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    first = create_provider(config, transport=FakeTransport([]))
    second = create_provider(config, transport=FakeTransport([]))

    assert first._semaphore is second._semaphore


def test_semaphore_is_released_after_transport_exception(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    semaphore = threading.BoundedSemaphore(1)
    failing = create_provider(
        config,
        transport=FakeTransport([TransportError("timeout", "timeout")]),
        semaphore=semaphore,
    )
    succeeding = create_provider(
        config,
        transport=FakeTransport([json_response(completion_payload())]),
        semaphore=semaphore,
    )

    with pytest.raises(ProviderError):
        failing.complete(request_for(config))

    assert succeeding.complete(request_for(config)).text == "Grounded answer."


def test_semaphore_is_released_after_unexpected_exception(tmp_path: Path) -> None:
    class ExplodingTransport:
        def post_json(self, url, headers, payload, *, timeout_seconds):
            raise RuntimeError("unexpected")

    config = remote_config(tmp_path)
    semaphore = threading.BoundedSemaphore(1)
    failing = create_provider(
        config, transport=ExplodingTransport(), semaphore=semaphore
    )
    succeeding = create_provider(
        config,
        transport=FakeTransport([json_response(completion_payload())]),
        semaphore=semaphore,
    )

    with pytest.raises(RuntimeError):
        failing.complete(request_for(config))

    assert succeeding.complete(request_for(config)).text == "Grounded answer."


def test_openai_maps_http_errors(tmp_path: Path) -> None:
    cases = [
        (401, "provider_authentication_failed"),
        (403, "provider_authentication_failed"),
        (400, "provider_request_rejected"),
        (422, "provider_request_rejected"),
        (500, "provider_unavailable"),
        (503, "provider_unavailable"),
    ]
    for status, expected in cases:
        config = remote_config(tmp_path)
        transport = FakeTransport(
            [HttpResponse(status, {}, b"{}", "application/json")]
        )
        provider = create_provider(config, transport=transport)

        with pytest.raises(ProviderError) as caught:
            provider.complete(request_for(config))
        assert caught.value.code == expected, status


def test_rate_limit_retry_is_bounded_and_respects_retry_after(
    tmp_path: Path,
) -> None:
    config = remote_config(tmp_path, ai_max_retries=1)
    transport = FakeTransport(
        [
            HttpResponse(429, {"Retry-After": "1"}, b"{}", "application/json"),
            json_response(completion_payload()),
        ]
    )
    sleeps: list[float] = []
    provider = create_provider(
        config, transport=transport, sleep_fn=sleeps.append
    )

    response = provider.complete(request_for(config))

    assert response.text == "Grounded answer."
    assert sleeps == [1.0]
    assert len(transport.calls) == 2


def test_rate_limit_with_long_retry_after_is_not_retried(tmp_path: Path) -> None:
    config = remote_config(tmp_path, ai_max_retries=2)
    transport = FakeTransport(
        [HttpResponse(429, {"Retry-After": "30"}, b"{}", "application/json")]
    )
    sleeps: list[float] = []
    provider = create_provider(
        config, transport=transport, sleep_fn=sleeps.append
    )

    with pytest.raises(ProviderError) as caught:
        provider.complete(request_for(config))

    assert caught.value.code == "provider_rate_limited"
    assert caught.value.retry_after_seconds == 30.0
    assert sleeps == []
    assert len(transport.calls) == 1


def test_rate_limit_without_retry_after_is_not_retried(tmp_path: Path) -> None:
    config = remote_config(tmp_path, ai_max_retries=2)
    transport = FakeTransport(
        [HttpResponse(429, {}, b"{}", "application/json")]
    )
    sleeps: list[float] = []
    provider = create_provider(
        config, transport=transport, sleep_fn=sleeps.append
    )

    with pytest.raises(ProviderError) as caught:
        provider.complete(request_for(config))
    assert caught.value.code == "provider_rate_limited"
    assert sleeps == []


def test_retry_limit_zero_does_not_retry(tmp_path: Path) -> None:
    config = remote_config(tmp_path, ai_max_retries=0)
    transport = FakeTransport(
        [HttpResponse(429, {"Retry-After": "1"}, b"{}", "application/json")]
    )
    provider = create_provider(config, transport=transport)

    with pytest.raises(ProviderError):
        provider.complete(request_for(config))
    assert len(transport.calls) == 1


def test_authentication_and_timeout_are_never_retried(tmp_path: Path) -> None:
    config = remote_config(tmp_path, ai_max_retries=2)

    auth_transport = FakeTransport(
        [HttpResponse(401, {}, b"{}", "application/json")]
    )
    auth_provider = create_provider(
        config, transport=auth_transport
    )
    with pytest.raises(ProviderError) as auth:
        auth_provider.complete(request_for(config))
    assert auth.value.code == "provider_authentication_failed"
    assert len(auth_transport.calls) == 1

    timeout_transport = FakeTransport([TransportError("timeout", "timeout")])
    timeout_provider = create_provider(
        config, transport=timeout_transport
    )
    with pytest.raises(ProviderError) as timeout:
        timeout_provider.complete(request_for(config))
    assert timeout.value.code == "provider_timeout"
    assert len(timeout_transport.calls) == 1


def test_transport_errors_are_normalized(tmp_path: Path) -> None:
    cases = [
        ("invalid_content_type", "provider_invalid_response"),
        ("response_too_large", "provider_invalid_response"),
        ("redirect_rejected", "provider_unavailable"),
        ("network_error", "provider_unavailable"),
        ("invalid_url", "provider_configuration_error"),
        ("invalid_headers", "provider_configuration_error"),
    ]
    for transport_code, provider_code in cases:
        config = remote_config(tmp_path)
        transport = FakeTransport(
            [TransportError(transport_code, "safe test error")]
        )
        provider = create_provider(config, transport=transport)

        with pytest.raises(ProviderError) as caught:
            provider.complete(request_for(config))
        assert caught.value.code == provider_code, transport_code


def test_invalid_provider_responses_are_rejected(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    invalid_bodies = [
        b"not json",
        json.dumps({"choices": []}).encode("utf-8"),
        json.dumps({"choices": [{"message": {"content": ""}}]}).encode("utf-8"),
        json.dumps({"choices": [{"message": {"content": 42}}]}).encode("utf-8"),
    ]
    for body in invalid_bodies:
        transport = FakeTransport(
            [HttpResponse(200, {}, body, "application/json")]
        )
        provider = create_provider(config, transport=transport)
        with pytest.raises(ProviderError) as caught:
            provider.complete(request_for(config))
        assert caught.value.code == "provider_invalid_response"


def test_concurrency_guard_allows_only_one_request(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    semaphore = threading.BoundedSemaphore(1)
    transport = FakeTransport([json_response(completion_payload())])
    provider = create_provider(
        config, transport=transport, semaphore=semaphore
    )
    semaphore.acquire()
    try:
        with pytest.raises(ProviderError) as caught:
            provider.complete(request_for(config))
        assert caught.value.code == "provider_rate_limited"
        assert transport.calls == []
    finally:
        semaphore.release()


def test_provider_errors_never_include_the_api_key(tmp_path: Path) -> None:
    config = remote_config(tmp_path)
    transport = FakeTransport(
        [HttpResponse(401, {}, b"provider body mentioning sk-test-secret", "application/json")]
    )
    provider = create_provider(config, transport=transport)

    with pytest.raises(ProviderError) as caught:
        provider.complete(request_for(config))

    assert "sk-test-secret" not in str(caught.value)
    assert caught.value.code == "provider_authentication_failed"
