"""AI assistant orchestration: preview, ask, grounding and citation safety."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from app.ai.answers import build_grounded_answer, insufficient_answer
from app.ai.config import AIConfig, resolve_ai_config
from app.ai.consent import consent_view
from app.ai.intent import (
    QuestionIntent,
    classify_question,
    intent_limitations,
    retrieval_question,
)
from app.ai.prompting import PreparedPrompt, build_prompt
from app.ai.providers import CompletionRequest, ProviderError, create_provider
from app.analysis.graph import node_details, statistics_payload
from app.analysis.graph_cache import get_repository_graph
from app.analysis.test_impact import get_test_catalog
from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import contains_secret_patterns
from app.services.context import ContextBudget, build_context
from app.services.coverage import coverage_summary_for_symbol
from app.services.repos import get_repository_row

MAX_QUESTION_CHARS = 1_000
MAX_HISTORY_MESSAGES = 6
MAX_HISTORY_CHARS = 8_000
MAX_HISTORY_MESSAGE_CHARS = 2_000
MAX_PROMPT_GRAPH_FILES = 4
MAX_GRAPH_RELATIONSHIPS = 8


@dataclass(slots=True)
class PreparedAIRequest:
    repo_id: int
    question: str
    history: list[dict[str, str]]
    intent: QuestionIntent
    config: AIConfig
    consent: dict[str, Any]
    context: dict[str, Any]
    evidence: list[dict[str, Any]]
    excluded_evidence: list[dict[str, Any]]
    structural_facts: list[str]
    prompt: PreparedPrompt
    generation: int
    warnings: list[str]

    @property
    def evidence_ids(self) -> list[str]:
        return [str(item["id"]) for item in self.evidence]


def _validate_question(question: str) -> str:
    value = (question or "").strip()
    if not value:
        raise AppError("A question is required.", code="invalid_question", status_code=400)
    if len(value) > MAX_QUESTION_CHARS:
        raise AppError(
            f"Questions are limited to {MAX_QUESTION_CHARS} characters.",
            code="question_too_long",
            status_code=400,
        )
    if contains_secret_patterns(value):
        raise AppError(
            "The question appears to contain a credential and was not sent.",
            code="question_contains_secret",
            status_code=400,
        )
    return value


def _validate_history(history: list[dict[str, str]] | None) -> list[dict[str, str]]:
    if not history:
        return []
    if len(history) > MAX_HISTORY_MESSAGES:
        raise AppError(
            f"Conversation history is limited to {MAX_HISTORY_MESSAGES} messages.",
            code="history_too_long",
            status_code=400,
        )
    cleaned: list[dict[str, str]] = []
    total = 0
    for turn in history:
        if not isinstance(turn, dict):
            raise AppError("Invalid conversation history.", code="invalid_history", status_code=400)
        role = turn.get("role")
        content = turn.get("content")
        if role not in {"user", "assistant"} or not isinstance(content, str):
            raise AppError("Invalid conversation history.", code="invalid_history", status_code=400)
        text = content.strip()
        if not text or len(text) > MAX_HISTORY_MESSAGE_CHARS:
            raise AppError(
                "Conversation messages are empty or too long.",
                code="invalid_history",
                status_code=400,
            )
        if contains_secret_patterns(text):
            raise AppError(
                "Conversation history appears to contain a credential.",
                code="history_contains_secret",
                status_code=400,
            )
        total += len(text)
        cleaned.append({"role": role, "content": text})
    if total > MAX_HISTORY_CHARS:
        raise AppError(
            "Conversation history is too large.",
            code="history_too_long",
            status_code=400,
        )
    return cleaned


def _context_budget(config: AIConfig) -> ContextBudget:
    # Leave room in the total prompt budget for system instructions, structural
    # facts, the question, conversation and JSON framing.
    context_tokens = max(256, int(config.max_context_tokens * 0.72))
    return ContextBudget(
        max_items=12,
        max_characters=max(1_000, context_tokens * 4),
        max_estimated_tokens=context_tokens,
        max_lines_per_item=80,
    )


def _graph_facts(
    connection: sqlite3.Connection,
    repo_id: int,
    evidence: list[dict[str, Any]],
    intent: QuestionIntent,
) -> tuple[list[str], list[str]]:
    if not intent.include_graph:
        return [], []
    try:
        view = get_repository_graph(connection, repo_id)
        stats = statistics_payload(view)
    except Exception:
        return [], ["Repository graph facts were unavailable for this request."]

    facts = [
        (
            f"{stats['files']} indexed files; {stats['resolved_pairs']} resolved "
            f"dependency pairs; {stats['isolated_files']} isolated files."
        ),
        "Languages: "
        + ", ".join(
            f"{language}={count}" for language, count in list(stats["languages"].items())[:8]
        ),
        "Most depended-on files: "
        + ", ".join(
            f"{item['path']} ({item['count']} inbound)"
            for item in stats["top_inbound"][:5]
        ),
        "Files with most outgoing imports: "
        + ", ".join(
            f"{item['path']} ({item['count']} outbound)"
            for item in stats["top_outbound"][:5]
        ),
    ]
    warnings: list[str] = []

    if intent.graph_mode in {"incoming", "outgoing", "both"}:
        seen: set[int] = set()
        for item in evidence:
            file_id = int(item["file_id"])
            if file_id in seen:
                continue
            seen.add(file_id)
            if len(seen) > MAX_PROMPT_GRAPH_FILES:
                break
            try:
                details = node_details(view, file_id)
            except Exception:
                warnings.append("Some direct dependency facts were unavailable.")
                break
            node = details["node"]
            incoming = [
                relation["node"]["path"]
                for relation in node["incoming"][:MAX_GRAPH_RELATIONSHIPS]
            ]
            outgoing = [
                relation["node"]["path"]
                for relation in node["outgoing"][:MAX_GRAPH_RELATIONSHIPS]
            ]
            if intent.graph_mode in {"incoming", "both"} and incoming:
                facts.append(f"{node['path']} is directly imported by: {', '.join(incoming)}.")
            if intent.graph_mode in {"outgoing", "both"} and outgoing:
                facts.append(f"{node['path']} directly imports: {', '.join(outgoing)}.")
    return facts, warnings


def _call_facts(
    connection: sqlite3.Connection,
    repo_id: int,
    evidence: list[dict[str, Any]],
    intent: QuestionIntent,
) -> tuple[list[str], list[str]]:
    """Backend-computed function call facts for grounded call questions."""
    if intent.name not in {"call_graph", "change_impact"}:
        return [], []
    facts: list[str] = []
    warnings: list[str] = []
    seen: set[int] = set()
    for item in evidence:
        if item.get("evidence_type") not in {"function", "method"}:
            continue
        file_id = int(item["file_id"])
        qualname = item.get("symbol_qualname") or item.get("symbol_name")
        if not qualname:
            continue
        row = connection.execute(
            """
            SELECT id, name, qualname, start_line
            FROM symbols
            WHERE repo_id = ? AND file_id = ? AND qualname = ?
            ORDER BY ABS(start_line - ?), id
            LIMIT 1
            """,
            (repo_id, file_id, str(qualname), int(item.get("start_line", 1))),
        ).fetchone()
        if row is None:
            continue
        symbol_id = int(row["id"])
        if symbol_id in seen:
            continue
        seen.add(symbol_id)
        if len(seen) > 3:
            break

        incoming = connection.execute(
            """
            SELECT src.qualname AS caller, f.rel_path AS path, e.line
            FROM edges e
            JOIN symbols src ON src.id = e.src_symbol_id
            JOIN files f ON f.id = e.src_file_id
            WHERE e.repo_id = ? AND e.kind = 'calls' AND e.status = 'resolved'
              AND e.dst_symbol_id = ?
            ORDER BY f.rel_path, e.line, e.id
            LIMIT 4
            """,
            (repo_id, symbol_id),
        ).fetchall()
        outgoing = connection.execute(
            """
            SELECT dst.qualname AS callee, f.rel_path AS path, e.line
            FROM edges e
            JOIN symbols dst ON dst.id = e.dst_symbol_id
            JOIN files f ON f.id = e.dst_file_id
            WHERE e.repo_id = ? AND e.kind = 'calls' AND e.status = 'resolved'
              AND e.src_symbol_id = ?
            ORDER BY f.rel_path, e.line, e.id
            LIMIT 4
            """,
            (repo_id, symbol_id),
        ).fetchall()
        unresolved = connection.execute(
            """
            SELECT e.target_specifier, e.line
            FROM edges e
            WHERE e.repo_id = ? AND e.kind = 'calls' AND e.status <> 'resolved'
              AND e.src_symbol_id = ?
            ORDER BY e.line, e.id
            LIMIT 4
            """,
            (repo_id, symbol_id),
        ).fetchall()

        label = str(row["qualname"])
        if incoming:
            facts.append(
                f"Static call edges into {label} from: "
                + ", ".join(
                    f"{call['caller']} at {call['path']}:{call['line']}"
                    for call in incoming
                )
                + "."
            )
        if outgoing:
            facts.append(
                f"Static call edges from {label} to: "
                + ", ".join(
                    f"{call['callee']} at {call['path']}:{call['line']}"
                    for call in outgoing
                )
                + "."
            )
        if unresolved:
            facts.append(
                f"Unresolved call sites in {label}: "
                + ", ".join(
                    f"{call['target_specifier']} at line {call['line']}"
                    for call in unresolved
                )
                + "."
            )
    if not facts:
        warnings.append("No resolved function call edges matched the selected evidence.")
    return facts, warnings


def _test_facts(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    evidence: list[dict[str, Any]],
    intent: QuestionIntent,
) -> tuple[list[str], list[str]]:
    """Backend-computed static test relationships for test-impact questions."""
    if intent.name not in {"test_impact", "change_impact"}:
        return [], []
    catalog = get_test_catalog(connection, repo_id, settings)
    facts: list[str] = []
    warnings: list[str] = []
    seen: set[int] = set()
    for item in evidence:
        if item.get("evidence_type") not in {"function", "method"}:
            continue
        qualname = item.get("symbol_qualname") or item.get("symbol_name")
        if not qualname:
            continue
        row = connection.execute(
            """
            SELECT id FROM symbols
            WHERE repo_id = ? AND file_id = ? AND qualname = ?
            ORDER BY ABS(start_line - ?), id LIMIT 1
            """,
            (
                repo_id,
                int(item["file_id"]),
                str(qualname),
                int(item.get("start_line", 1)),
            ),
        ).fetchone()
        if row is None:
            continue
        symbol_id = int(row["id"])
        if symbol_id in seen:
            continue
        seen.add(symbol_id)
        if len(seen) > 3:
            break
        pairs = catalog.function_tests.get(symbol_id, [])
        if not pairs:
            facts.append(
                f"No discovered tests statically reach {qualname} through resolved call edges."
            )
            continue
        ordered = sorted(pairs, key=lambda pair: (0 if pair[1].direct else 1, pair[1].depth, pair[0]))
        facts.append(
            f"Potentially affected tests for {qualname}: "
            + "; ".join(
                f"{catalog.by_id[test_id].name} at {catalog.by_id[test_id].path}:"
                f"{catalog.by_id[test_id].start_line} "
                f"({'direct' if relation.direct else f'transitive depth {relation.depth}'})"
                for test_id, relation in ordered[:5]
                if test_id in catalog.by_id
            )
            + "."
        )
    if not facts:
        warnings.append("No function evidence was selected for test-impact facts.")
    return facts, warnings


def _coverage_facts(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    evidence: list[dict[str, Any]],
    intent: QuestionIntent,
) -> tuple[list[str], list[str]]:
    if intent.name not in {"coverage", "change_impact", "test_impact"}:
        return [], []
    facts: list[str] = []
    warnings: list[str] = []
    seen: set[int] = set()
    for item in evidence:
        if item.get("evidence_type") not in {"function", "method"}:
            continue
        qualname = item.get("symbol_qualname") or item.get("symbol_name")
        if not qualname:
            continue
        row = connection.execute(
            """
            SELECT id FROM symbols
            WHERE repo_id = ? AND file_id = ? AND qualname = ?
            ORDER BY ABS(start_line - ?), id LIMIT 1
            """,
            (
                repo_id,
                int(item["file_id"]),
                str(qualname),
                int(item.get("start_line", 1)),
            ),
        ).fetchone()
        if row is None:
            continue
        symbol_id = int(row["id"])
        if symbol_id in seen:
            continue
        seen.add(symbol_id)
        if len(seen) > 3:
            break
        summary = coverage_summary_for_symbol(connection, repo_id, symbol_id, settings)
        report = summary.get("report")
        if report is None:
            facts.append(
                f"No runtime coverage report has been imported for {qualname}."
            )
            continue
        freshness = report["freshness"]["status"]
        facts.append(
            f"Active coverage report #{report['id']} is {freshness}; "
            f"{report['matched_files']} matched and {report['unmatched_files']} unmatched files; "
            f"{report['covered_lines']}/{report['executable_lines']} reported lines executed."
        )
        coverage = summary.get("coverage")
        if coverage is None:
            facts.append(f"No runtime coverage evidence overlaps {qualname}.")
        else:
            facts.append(
                f"Runtime coverage for {qualname}: {summary['status']}, "
                f"{coverage['covered_lines']} covered and {coverage['uncovered_lines']} "
                f"uncovered reported executable line(s); freshness {freshness}."
            )
    if not facts:
        warnings.append("No function evidence was selected for coverage facts.")
    return facts, warnings


def _prepare(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    question: str,
    history: list[dict[str, str]],
    language: str | None,
    directory: str | None,
) -> PreparedAIRequest:
    repository = get_repository_row(connection, repo_id)
    config = resolve_ai_config(settings)
    consent = consent_view(connection, repo_id, config)
    intent = classify_question(question, history)
    generation = int(repository["index_generation"])

    context = build_context(
        connection,
        repo_id,
        settings,
        question=retrieval_question(question, history),
        search_type="all",
        language=language,
        directory=directory,
        budget=_context_budget(config),
        expected_generation=generation,
    )
    evidence = list(context.get("selected_evidence", []))
    excluded = list(context.get("excluded_evidence", []))
    if any(contains_secret_patterns(str(item.get("snippet", ""))) for item in evidence):
        raise AppError(
            "The selected evidence failed the final secret check.",
            code="sensitive_evidence",
            status_code=403,
        )

    facts, graph_warnings = _graph_facts(connection, repo_id, evidence, intent)
    call_facts, call_warnings = _call_facts(connection, repo_id, evidence, intent)
    facts.extend(call_facts)
    graph_warnings.extend(call_warnings)
    test_facts, test_warnings = _test_facts(
        connection, repo_id, settings, evidence, intent
    )
    facts.extend(test_facts)
    graph_warnings.extend(test_warnings)
    coverage_facts, coverage_warnings = _coverage_facts(
        connection, repo_id, settings, evidence, intent
    )
    facts.extend(coverage_facts)
    graph_warnings.extend(coverage_warnings)
    prompt = build_prompt(
        question=question,
        history=history,
        evidence=evidence,
        structural_facts=facts,
        generation=generation,
    )
    warnings = [*context.get("warnings", []), *graph_warnings]
    return PreparedAIRequest(
        repo_id=repo_id,
        question=question,
        history=history,
        intent=intent,
        config=config,
        consent=consent,
        context=context,
        evidence=evidence,
        excluded_evidence=excluded,
        structural_facts=facts,
        prompt=prompt,
        generation=generation,
        warnings=warnings,
    )


def _context_summary(prepared: PreparedAIRequest) -> dict[str, Any]:
    return {
        "generation": prepared.generation,
        "evidence_count": len(prepared.evidence),
        "estimated_tokens": prepared.context.get("estimated_tokens", 0),
        "completeness": prepared.context.get("completeness", "empty"),
        "warnings": prepared.warnings,
    }


def _map_provider_error(error: ProviderError) -> AppError:
    statuses = {
        "provider_timeout": 504,
        "provider_rate_limited": 429,
        "provider_authentication_failed": 502,
        "provider_unavailable": 503,
        "provider_invalid_response": 502,
        "provider_request_rejected": 502,
        "provider_configuration_error": 409,
    }
    details = (
        {"retry_after_seconds": error.retry_after_seconds}
        if error.retry_after_seconds is not None
        else None
    )
    return AppError(
        error.message,
        code=error.code,
        status_code=statuses.get(error.code, 502),
        details=details,
    )


def preview_request(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    question: str,
    history: list[dict[str, str]] | None = None,
    language: str | None = None,
    directory: str | None = None,
) -> dict[str, Any]:
    cleaned_question = _validate_question(question)
    cleaned_history = _validate_history(history)
    prepared = _prepare(
        connection,
        repo_id,
        settings,
        question=cleaned_question,
        history=cleaned_history,
        language=language,
        directory=directory,
    )
    blocking: list[str] = []
    if not prepared.config.enabled:
        blocking.append("ai_disabled")
    elif not prepared.config.configured:
        blocking.append("ai_not_configured")
    if prepared.config.enabled and prepared.config.configured and not prepared.consent["consent_current"]:
        blocking.append("ai_consent_required")
    if not prepared.evidence:
        blocking.append("insufficient_evidence")
    if prepared.prompt.estimated_tokens > prepared.config.max_context_tokens:
        blocking.append("context_too_large")

    return {
        "repo_id": repo_id,
        "question": cleaned_question,
        "intent": {"name": prepared.intent.name, "reason": prepared.intent.reason},
        "can_send": not blocking,
        "blocking_reasons": blocking,
        "provider": {
            "name": prepared.config.provider,
            "model": prepared.config.model or None,
            "local": prepared.config.local,
        },
        "consent": {
            "required": prepared.consent["consent_required"],
            "consented": prepared.consent["consented"],
            "current": prepared.consent["consent_current"],
            "consented_at": prepared.consent["consented_at"],
            "config_fingerprint": prepared.config.fingerprint,
        },
        "evidence": prepared.evidence,
        "excluded_evidence": prepared.excluded_evidence,
        "context": _context_summary(prepared),
        "messages": [
            {"role": message.role, "content": message.content}
            for message in prepared.prompt.messages
        ],
        "estimated_prompt_tokens": prepared.prompt.estimated_tokens,
        "max_context_tokens": prepared.config.max_context_tokens,
        "max_output_tokens": prepared.config.max_output_tokens,
        "payload_hash": prepared.prompt.payload_hash,
        "structural_facts": prepared.structural_facts,
        "limitations": intent_limitations(prepared.intent),
        "warnings": prepared.warnings,
    }


def ask_question(
    connection: sqlite3.Connection,
    repo_id: int,
    settings: Settings,
    *,
    question: str,
    history: list[dict[str, str]] | None = None,
    language: str | None = None,
    directory: str | None = None,
    preview_hash: str | None = None,
) -> dict[str, Any]:
    cleaned_question = _validate_question(question)
    cleaned_history = _validate_history(history)

    repository = get_repository_row(connection, repo_id)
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

    prepared = _prepare(
        connection,
        repo_id,
        settings,
        question=cleaned_question,
        history=cleaned_history,
        language=language,
        directory=directory,
    )
    if prepared.prompt.estimated_tokens > config.max_context_tokens:
        raise AppError(
            "The prompt exceeds the configured context budget.",
            code="context_too_large",
            status_code=413,
            details={
                "estimated_tokens": prepared.prompt.estimated_tokens,
                "max_context_tokens": config.max_context_tokens,
            },
        )
    if preview_hash is not None and preview_hash != prepared.prompt.payload_hash:
        raise AppError(
            "The preview no longer matches the current evidence. Preview again.",
            code="preview_stale",
            status_code=409,
        )
    if not prepared.evidence:
        return insufficient_answer(
            question=cleaned_question,
            repo_id=repo_id,
            intent={"name": prepared.intent.name, "reason": prepared.intent.reason},
            generation=prepared.generation,
            evidence=prepared.evidence,
            context=_context_summary(prepared),
            limitations=intent_limitations(prepared.intent),
            provider=None,
            usage=None,
            preview_hash=prepared.prompt.payload_hash,
            reason="No validated source evidence matched the question.",
            warnings=prepared.warnings,
        )

    # Recheck consent/config and generation immediately before transmission.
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
    latest_repository = get_repository_row(connection, repo_id)
    if int(latest_repository["index_generation"]) != prepared.generation:
        raise AppError(
            "The repository index changed before transmission. Retry.",
            code="stale_evidence",
            status_code=409,
        )

    provider = create_provider(latest_config)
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

    # A provider call may take time. Rebuild the exact same request and compare
    # the payload hash so evidence from a changed repository cannot be returned.
    latest_repository = get_repository_row(connection, repo_id)
    if int(latest_repository["index_generation"]) != prepared.generation:
        raise AppError(
            "The repository index changed while the provider was running. Retry.",
            code="stale_evidence",
            status_code=409,
        )
    refreshed = _prepare(
        connection,
        repo_id,
        settings,
        question=cleaned_question,
        history=cleaned_history,
        language=language,
        directory=directory,
    )
    if refreshed.prompt.payload_hash != prepared.prompt.payload_hash:
        raise AppError(
            "Repository evidence changed while the provider was running. Retry.",
            code="stale_evidence",
            status_code=409,
        )
    if refreshed.config.fingerprint != prepared.config.fingerprint:
        raise AppError(
            "AI configuration changed while the provider was running. Retry.",
            code="provider_configuration_error",
            status_code=409,
        )
    latest_config_after = resolve_ai_config(settings)
    if not latest_config_after.enabled:
        raise AppError(
            "AI was disabled while the provider was running. Retry after enabling it.",
            code="ai_disabled",
            status_code=409,
        )
    if not latest_config_after.configured:
        raise AppError(
            "AI provider configuration became invalid while the provider was running. Retry.",
            code="ai_not_configured",
            status_code=409,
        )
    if not consent_view(connection, repo_id, latest_config_after)["consent_current"]:
        raise AppError(
            "AI consent changed while the provider was running. Retry.",
            code="ai_consent_required",
            status_code=409,
        )

    usage = response.usage
    return build_grounded_answer(
        text=response.text,
        question=cleaned_question,
        repo_id=repo_id,
        intent={"name": prepared.intent.name, "reason": prepared.intent.reason},
        generation=prepared.generation,
        evidence=prepared.evidence,
        context=_context_summary(prepared),
        limitations=intent_limitations(prepared.intent),
        provider=response.provider,
        usage=usage,
        preview_hash=prepared.prompt.payload_hash,
    )
