"""Structured answer parsing and backend citation validation."""

from __future__ import annotations

import json
from typing import Any

from app.ai.providers.base import ProviderInfo, TokenUsage


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2:
            lines = lines[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]
            stripped = "\n".join(lines).strip()
    return stripped


def parse_model_output(text: str) -> dict[str, Any] | None:
    stripped = _strip_fences(text)
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(stripped[start : end + 1])
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _citation(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "evidence_id": item["id"],
        "path": item["path"],
        "start_line": item["start_line"],
        "end_line": item["end_line"],
        "language": item.get("language"),
        "evidence_type": item.get("evidence_type"),
        "symbol": item.get("symbol_name"),
    }


def build_grounded_answer(
    *,
    text: str,
    question: str,
    repo_id: int,
    intent: dict[str, str],
    generation: int,
    evidence: list[dict[str, Any]],
    context: dict[str, Any],
    limitations: list[str],
    provider: ProviderInfo,
    usage: TokenUsage | None,
    preview_hash: str,
) -> dict[str, Any]:
    allowed = {str(item["id"]): item for item in evidence}
    payload = parse_model_output(text)
    if payload is None:
        return insufficient_answer(
            question=question,
            repo_id=repo_id,
            intent=intent,
            generation=generation,
            evidence=evidence,
            context=context,
            limitations=limitations,
            provider=provider,
            usage=usage,
            preview_hash=preview_hash,
            reason="The provider returned malformed structured output.",
            warnings=[
                *context.get("warnings", []),
                "The provider response was malformed and could not be parsed safely.",
            ],
        )

    direct_answer = payload.get("direct_answer")
    explanation = payload.get("explanation")
    claims_payload = payload.get("claims")
    model_missing = payload.get("missing_evidence")
    if not isinstance(direct_answer, str) or not direct_answer.strip():
        direct_answer = ""
    if not isinstance(explanation, str):
        explanation = ""
    if not isinstance(model_missing, str):
        model_missing = None
    if not isinstance(claims_payload, list):
        claims_payload = []

    warnings = list(context.get("warnings", []))
    invalid_count = 0
    downgraded_count = 0
    claims: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    seen_citations: set[str] = set()

    for raw_claim in claims_payload:
        if not isinstance(raw_claim, dict):
            continue
        claim_text = raw_claim.get("text")
        if not isinstance(claim_text, str) or not claim_text.strip():
            continue
        raw_ids = raw_claim.get("evidence_ids")
        ids = [item for item in raw_ids if isinstance(item, str)] if isinstance(raw_ids, list) else []
        valid_ids = [item for item in ids if item in allowed]
        invalid_count += len(ids) - len(valid_ids)
        support = str(raw_claim.get("support", "inference")).casefold()
        supported = support in {"evidence", "supported", "verified"}
        if supported and not valid_ids:
            supported = False
            downgraded_count += 1
        claim_citations = []
        for evidence_id in valid_ids:
            if evidence_id not in seen_citations:
                seen_citations.add(evidence_id)
                citation = _citation(allowed[evidence_id])
                citations.append(citation)
            claim_citations.append(_citation(allowed[evidence_id]))
        claims.append(
            {
                "text": claim_text.strip(),
                "support": "supported" if supported else "inferred",
                "evidence_ids": valid_ids,
                "citations": claim_citations,
            }
        )

    if invalid_count:
        warnings.append(
            f"Removed {invalid_count} citation(s) that were not in the supplied evidence."
        )
    if downgraded_count:
        warnings.append(
            f"Marked {downgraded_count} claim(s) as inferred because their citations were invalid."
        )

    supported_claims = [claim for claim in claims if claim["support"] == "supported"]
    if not supported_claims:
        return insufficient_answer(
            question=question,
            repo_id=repo_id,
            intent=intent,
            generation=generation,
            evidence=evidence,
            context=context,
            limitations=limitations,
            provider=provider,
            usage=usage,
            preview_hash=preview_hash,
            reason=model_missing
            or "The model returned no claim supported by a valid evidence ID.",
            warnings=warnings,
        )

    distinct_files = {citation["path"] for citation in citations}
    inferred_count = len(claims) - len(supported_claims)
    completeness = context.get("completeness")
    if invalid_count or completeness not in {"complete", "partial"}:
        label = "low"
        reason = "The context was incomplete or some citations were invalid."
    elif completeness == "complete" and inferred_count == 0 and len(distinct_files) >= 2:
        label = "high"
        reason = "Multiple files were cited, no claims were inferred, and the context was complete."
    else:
        label = "medium"
        reason = "At least one source-backed claim is present, but the context or claims are partial."

    if not direct_answer:
        direct_answer = supported_claims[0]["text"]

    return {
        "repo_id": repo_id,
        "question": question,
        "intent": intent,
        "status": "answered",
        "generation": generation,
        "answer": {
            "direct_answer": direct_answer.strip(),
            "explanation": explanation.strip() or None,
            "claims": claims,
            "confidence": {"label": label, "reason": reason},
            "missing_evidence": model_missing,
        },
        "citations": citations,
        "evidence_ids": [str(item["id"]) for item in evidence],
        "context": context,
        "limitations": limitations,
        "warnings": warnings,
        "provider": {"name": provider.name, "model": provider.model, "local": provider.local},
        "usage": _usage_payload(usage),
        "preview_hash": preview_hash,
    }


def insufficient_answer(
    *,
    question: str,
    repo_id: int,
    intent: dict[str, str],
    generation: int,
    evidence: list[dict[str, Any]],
    context: dict[str, Any],
    limitations: list[str],
    provider: ProviderInfo | None,
    usage: TokenUsage | None,
    preview_hash: str,
    reason: str,
    warnings: list[str],
) -> dict[str, Any]:
    return {
        "repo_id": repo_id,
        "question": question,
        "intent": intent,
        "status": "insufficient_evidence",
        "generation": generation,
        "answer": {
            "direct_answer": (
                "The indexed source evidence does not support a reliable answer to this question. "
                "Try a narrower question, a specific file or symbol, or re-index the repository."
            ),
            "explanation": None,
            "claims": [],
            "confidence": {
                "label": "insufficient",
                "reason": "No claim with a valid supporting evidence ID was produced.",
            },
            "missing_evidence": reason,
        },
        "citations": [],
        "evidence_ids": [str(item["id"]) for item in evidence],
        "context": context,
        "limitations": limitations,
        "warnings": warnings,
        "provider": (
            {"name": provider.name, "model": provider.model, "local": provider.local}
            if provider is not None
            else None
        ),
        "usage": _usage_payload(usage),
        "preview_hash": preview_hash,
    }


def _usage_payload(usage: TokenUsage | None) -> dict[str, Any] | None:
    if usage is None:
        return None
    return {
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "total_tokens": usage.total_tokens,
        "estimated": False,
    }
