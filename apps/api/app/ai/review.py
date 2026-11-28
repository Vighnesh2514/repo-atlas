"""Phase 8.3 grounded AI code review orchestration."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from app.ai.config import AIConfig, resolve_ai_config
from app.ai.consent import consent_view
from app.ai.providers import CompletionRequest, ProviderError, create_provider
from app.ai.review_evidence import (
    MAX_DEPENDENT_EVIDENCE,
    MAX_REVIEW_CHANGED_FILES,
    MAX_REVIEW_EVIDENCE,
    MAX_TEST_EVIDENCE,
    build_review_context,
)
from app.ai.review_findings import MAX_FINDINGS, build_review_findings
from app.ai.review_report_store import register_report
from app.ai.review_prompt import (
    REVIEW_CATEGORIES,
    REVIEW_CONFIDENCES,
    REVIEW_SEVERITIES,
    REVIEW_STATUSES,
    PreparedReviewPrompt,
    build_review_prompt,
)
from app.ai.service import _map_provider_error
from app.analysis.change_impact import ChangeImpactLimits, analyze_change_impact
from app.core.config import Settings
from app.core.errors import AppError
from app.git.repository import inspect_repository, require_exact_repository
from app.git.runner import GitRunner
from app.services.repos import get_repository_row

REVIEW_SCOPES = ("working", "staged", "unstaged")
_MAX_REVIEW_DEPTH = 3
_MAX_REVIEW_NODES = 120
_MAX_REVIEW_EDGES = 240


@dataclass(slots=True)
class PreparedReview:
    repo_id: int
    scope: str
    config: AIConfig
    consent: dict[str, Any]
    generation: int
    root_path: str
    impact: dict[str, Any]
    review_context: dict[str, Any]
    prompt: PreparedReviewPrompt
    blocking: list[str]
    warnings: list[str]


def review_status(
    connection: sqlite3.Connection, repo_id: int, settings: Settings
) -> dict[str, object]:
    repository = get_repository_row(connection, repo_id)
    config = resolve_ai_config(settings)
    consent = consent_view(connection, repo_id, config)
    blocking: list[str] = []
    if not config.enabled:
        blocking.append("ai_disabled")
    elif not config.configured:
        blocking.append("ai_not_configured")
    elif not consent["consent_current"]:
        blocking.append("ai_consent_required")
    return {
        "repo_id": repo_id,
        "ai": {
            "enabled": config.enabled,
            "configured": config.configured,
            "provider": config.provider,
            "model": config.model or None,
            "local": config.local,
            "config_error": config.error,
            "limits": config.limits(),
        },
        "consent": {
            "required": consent["consent_required"],
            "consented": consent["consented"],
            "current": consent["consent_current"],
            "consented_at": consent["consented_at"],
            "config_fingerprint": config.fingerprint,
        },
        "review": {
            "can_review": not blocking,
            "blocking_reasons": blocking,
            "scopes": list(REVIEW_SCOPES),
            "categories": list(REVIEW_CATEGORIES),
            "severities": list(REVIEW_SEVERITIES),
            "statuses": list(REVIEW_STATUSES),
            "confidences": list(REVIEW_CONFIDENCES),
            "limits": {
                "max_changed_files": MAX_REVIEW_CHANGED_FILES,
                "max_evidence": MAX_REVIEW_EVIDENCE,
                "max_findings": MAX_FINDINGS,
                "max_direct_dependents": MAX_DEPENDENT_EVIDENCE,
                "max_tests": MAX_TEST_EVIDENCE,
                "max_depth": _MAX_REVIEW_DEPTH,
            },
        },
        "index": {
            "generation": int(repository["index_generation"]),
            "last_indexed_at": repository["last_indexed_at"],
            "status": repository["status"],
        },
    }


def _prepare(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    scope: str,
) -> PreparedReview:
    config = resolve_ai_config(settings)
    consent = consent_view(connection, repo_id, config)
    runner = GitRunner(settings)
    context = require_exact_repository(inspect_repository(connection, repo_id, runner))
    impact = analyze_change_impact(
        connection,
        repo_id,
        context,
        runner,
        settings,
        limits=ChangeImpactLimits(
            max_depth=_MAX_REVIEW_DEPTH,
            max_nodes=_MAX_REVIEW_NODES,
            max_edges=_MAX_REVIEW_EDGES,
            max_changed_files=MAX_REVIEW_CHANGED_FILES,
        ),
    )
    review_context = build_review_context(
        connection,
        repo_id,
        context,
        runner,
        settings,
        scope=scope,
        impact=impact,
    )
    prompt = build_review_prompt(
        scope=scope,
        generation=int(impact["generation"]),
        changed_files=list(review_context["changed_files"]),
        changed_symbols=list(review_context["changed_symbols"]),
        facts=list(review_context["facts"]),
        evidence=list(review_context["evidence"]),
        freshness=dict(review_context["freshness"]),
        config_fingerprint=config.fingerprint,
    )
    blocking: list[str] = []
    if not config.enabled:
        blocking.append("ai_disabled")
    elif not config.configured:
        blocking.append("ai_not_configured")
    elif not consent["consent_current"]:
        blocking.append("ai_consent_required")
    if not review_context["changed_files"]:
        blocking.append("no_changes_in_scope")
    if not review_context["evidence"]:
        blocking.append("insufficient_evidence")
    elif not any(
        str(item.get("relation")) in {"changed", "changed_symbol"}
        for item in review_context["evidence"]
    ):
        blocking.append("insufficient_changed_evidence")
    if prompt.estimated_tokens > config.max_context_tokens:
        blocking.append("context_too_large")

    warnings = list(impact.get("meta", {}).get("warnings", []))
    freshness = review_context["freshness"]
    if freshness.get("state") not in {None, "current"}:
        warnings.append(
            f"Index freshness is {freshness.get('state')}. Dependency and test evidence may not reflect the current working tree."
        )
    if review_context["evidence_truncated"]:
        warnings.append("Review evidence was truncated by the server evidence budget.")
    if review_context["changed_files_truncated"]:
        warnings.append("The review change set was truncated by the server changed-file budget.")
    if review_context["excluded_evidence"]:
        warnings.append(
            f"{len(review_context['excluded_evidence'])} evidence candidate(s) were excluded for safety or availability reasons."
        )

    return PreparedReview(
        repo_id=repo_id,
        scope=scope,
        config=config,
        consent=consent,
        generation=int(impact["generation"]),
        root_path=str(context.root),
        impact=impact,
        review_context=review_context,
        prompt=prompt,
        blocking=blocking,
        warnings=warnings,
    )


def _consent_payload(prepared: PreparedReview) -> dict[str, object]:
    return {
        "required": prepared.consent["consent_required"],
        "consented": prepared.consent["consented"],
        "current": prepared.consent["consent_current"],
        "consented_at": prepared.consent["consented_at"],
        "config_fingerprint": prepared.config.fingerprint,
    }


def _provider_payload(prepared: PreparedReview) -> dict[str, object]:
    return {
        "name": prepared.config.provider,
        "model": prepared.config.model or None,
        "local": prepared.config.local,
    }


def _context_payload(prepared: PreparedReview) -> dict[str, object]:
    freshness = prepared.review_context["freshness"]
    state = str(freshness.get("state", "unknown"))
    completeness = (
        "complete"
        if state == "current"
        and not prepared.review_context["evidence_truncated"]
        and not prepared.review_context["changed_files_truncated"]
        else ("partial" if state != "unavailable" else "unavailable")
    )
    return {
        "generation": prepared.generation,
        "evidence_count": len(prepared.review_context["evidence"]),
        "estimated_tokens": prepared.prompt.estimated_tokens,
        "completeness": completeness,
        "freshness_state": state,
        "content_verified": bool(freshness.get("content_verified", False)),
        "warnings": prepared.warnings,
    }


def _review_limitations(prepared: PreparedReview) -> list[str]:
    return [
        "Findings are derived only from the bounded evidence supplied in this request.",
        "Confirmed means directly supported by changed source evidence; potential and recommendation are not proven defects.",
        "Static dependencies are not runtime calls. No test was executed and no pass/fail result is claimed.",
        "The model cannot read files, run commands, modify code, fetch URLs or perform Git operations.",
        "Index freshness and evidence exclusions are reported explicitly; stale or partial context is not presented as verified current behavior.",
    ]


def preview_review(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    scope: str,
) -> dict[str, object]:
    prepared = _prepare(connection, repo_id, settings, scope=scope)
    review_context = prepared.review_context
    return {
        "repo_id": repo_id,
        "scope": scope,
        "git": prepared.impact.get("git", {}),
        "freshness": review_context["freshness"],
        "can_send": not prepared.blocking,
        "blocking_reasons": prepared.blocking,
        "provider": _provider_payload(prepared),
        "consent": _consent_payload(prepared),
        "evidence": review_context["evidence"],
        "excluded_evidence": review_context["excluded_evidence"],
        "changed_files": review_context["changed_files"],
        "changed_symbols": review_context["changed_symbols"],
        "impact": review_context["impact"],
        "summary": {
            "changed_file_count": len(review_context["changed_files"]),
            "changed_symbol_count": len(review_context["changed_symbols"]),
            "evidence_count": len(review_context["evidence"]),
            "direct_dependents": int(review_context["summary"].get("direct_count", 0)),
            "indirect_dependents": int(review_context["summary"].get("indirect_count", 0)),
            "suggested_tests": int(review_context["summary"].get("test_count", 0)),
            "freshness_state": review_context["freshness"].get("state"),
        },
        "context": _context_payload(prepared),
        "messages": [
            {"role": message.role, "content": message.content}
            for message in prepared.prompt.messages
        ],
        "estimated_prompt_tokens": prepared.prompt.estimated_tokens,
        "max_context_tokens": prepared.config.max_context_tokens,
        "max_output_tokens": prepared.config.max_output_tokens,
        "payload_hash": prepared.prompt.payload_hash,
        "structural_facts": review_context["facts"],
        "limitations": _review_limitations(prepared),
        "warnings": prepared.warnings,
    }


def execute_review(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    scope: str,
    preview_hash: str,
) -> dict[str, object]:
    # Reuse the existing consent/config gate before building source evidence.
    config = resolve_ai_config(settings)
    if not config.enabled:
        raise AppError("AI is disabled.", code="ai_disabled", status_code=409)
    if not config.configured:
        raise AppError(
            "AI provider configuration is incomplete.",
            code="ai_not_configured",
            status_code=409,
            details={"reason": config.error or "not_configured"},
        )
    consent = consent_view(connection, repo_id, config)
    if not consent["consent_current"]:
        raise AppError(
            "Repository source-transmission consent is required.",
            code="ai_consent_required",
            status_code=409,
            details={"config_fingerprint": config.fingerprint},
        )

    prepared = _prepare(connection, repo_id, settings, scope=scope)
    if "no_changes_in_scope" in prepared.blocking:
        raise AppError(
            "There are no changes in the selected review scope.",
            code="review_no_changes",
            status_code=409,
        )
    if "insufficient_evidence" in prepared.blocking or "insufficient_changed_evidence" in prepared.blocking:
        raise AppError(
            "No reviewable changed-source evidence was available for the selected changes.",
            code="review_insufficient_evidence",
            status_code=409,
        )
    if "context_too_large" in prepared.blocking:
        raise AppError(
            "The review prompt exceeds the configured context budget.",
            code="context_too_large",
            status_code=413,
            details={
                "estimated_tokens": prepared.prompt.estimated_tokens,
                "max_context_tokens": prepared.config.max_context_tokens,
            },
        )
    if preview_hash != prepared.prompt.payload_hash:
        raise AppError(
            "The review preview no longer matches the current changes. Preview again.",
            code="review_preview_stale",
            status_code=409,
        )

    latest_config = resolve_ai_config(settings)
    latest_consent = consent_view(connection, repo_id, latest_config)
    if (
        latest_config.fingerprint != prepared.config.fingerprint
        or not latest_consent["consent_current"]
    ):
        raise AppError(
            "AI consent or configuration changed. Preview again.",
            code="ai_consent_required",
            status_code=409,
        )

    provider = None
    try:
        provider = create_provider(latest_config)
    except ProviderError as error:
        raise _map_provider_error(error) from None
    request = CompletionRequest(
        model=latest_config.model,
        messages=prepared.prompt.messages,
        max_output_tokens=latest_config.max_output_tokens,
        temperature=latest_config.temperature,
    )
    try:
        response = provider.complete(request)
    except ProviderError as error:
        raise _map_provider_error(error) from None

    latest_repository = get_repository_row(connection, repo_id)
    if int(latest_repository["index_generation"]) != prepared.generation:
        raise AppError(
            "The repository index changed while the review provider was running. Retry.",
            code="stale_evidence",
            status_code=409,
        )
    refreshed = _prepare(connection, repo_id, settings, scope=scope)
    if refreshed.prompt.payload_hash != prepared.prompt.payload_hash:
        raise AppError(
            "Repository changes were detected while the review provider was running. Retry.",
            code="stale_evidence",
            status_code=409,
        )
    latest_config_after = resolve_ai_config(settings)
    if latest_config_after.fingerprint != prepared.config.fingerprint:
        raise AppError(
            "AI configuration changed while the review provider was running. Retry.",
            code="provider_configuration_error",
            status_code=409,
        )
    if not latest_config_after.enabled:
        raise AppError(
            "AI was disabled while the review provider was running. Retry after enabling it.",
            code="ai_disabled",
            status_code=409,
        )
    if not latest_config_after.configured:
        raise AppError(
            "AI provider configuration became invalid while the review provider was running. Retry.",
            code="ai_not_configured",
            status_code=409,
        )
    if not consent_view(connection, repo_id, latest_config_after)["consent_current"]:
        raise AppError(
            "AI consent changed while the review provider was running. Retry.",
            code="ai_consent_required",
            status_code=409,
        )

    validated = build_review_findings(
        text=response.text,
        evidence=list(prepared.review_context["evidence"]),
        scope=scope,
        generation=prepared.generation,
        repo_id=repo_id,
    )
    usage = response.usage
    result_payload = {
        **validated,
        "git": prepared.impact.get("git", {}),
        "freshness": prepared.review_context["freshness"],
        "evidence": prepared.review_context["evidence"],
        "excluded_evidence": prepared.review_context["excluded_evidence"],
        "evidence_ids": [str(item["id"]) for item in prepared.review_context["evidence"]],
        "context": _context_payload(prepared),
        "summary_context": {
            "changed_file_count": len(prepared.review_context["changed_files"]),
            "changed_symbol_count": len(prepared.review_context["changed_symbols"]),
            "direct_dependents": int(prepared.review_context["summary"].get("direct_count", 0)),
            "indirect_dependents": int(prepared.review_context["summary"].get("indirect_count", 0)),
            "suggested_tests": int(prepared.review_context["summary"].get("test_count", 0)),
        },
        "limitations": _review_limitations(prepared),
        "warnings": [*prepared.warnings, *validated.get("warnings", [])],
        "provider": {
            "name": response.provider.name,
            "model": response.provider.model,
            "local": response.provider.local,
        },
        "usage": (
            {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
                "estimated": False,
            }
            if usage is not None
            else None
        ),
        "preview_hash": prepared.prompt.payload_hash,
        "max_output_tokens": prepared.config.max_output_tokens,
    }
    result_payload["report_id"] = register_report(
        repo_id,
        result_payload,
        prepared.review_context,
        root_path=prepared.root_path,
    )
    return result_payload
