"""Server-side validation of structured AI review findings.

The model never supplies trusted locations. Every finding is resolved back to
backend-built evidence IDs, and unsupported claims are dropped or downgraded.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.ai.answers import parse_model_output

MAX_FINDINGS = 20
MAX_RAW_FINDINGS = 50
MAX_EVIDENCE_PER_FINDING = 8
MAX_TITLE_CHARS = 240
MAX_EXPLANATION_CHARS = 4_000
MAX_WHY_CHARS = 2_000
MAX_REMEDIATION_CHARS = 2_000
MAX_MISSING_CHARS = 1_000

CATEGORIES = frozenset(
    {
        "correctness",
        "security",
        "error_handling",
        "data_validation",
        "breaking_change",
        "performance",
        "test_coverage",
        "maintainability",
        "other",
    }
)
SEVERITIES = frozenset({"critical", "high", "medium", "low", "info"})
STATUSES = frozenset({"confirmed", "potential", "recommendation"})
CONFIDENCES = frozenset({"high", "medium", "low"})
_SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
_STATUS_ORDER = {"confirmed": 0, "potential": 1, "recommendation": 2}
_CHANGED_EVIDENCE_TYPES = frozenset({"changed_hunk", "changed_symbol"})


def _text(value: object, max_chars: int) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    return stripped[:max_chars]


def _citation(item: dict[str, Any]) -> dict[str, object]:
    return {
        "evidence_id": item["id"],
        "path": item["path"],
        "start_line": item["start_line"],
        "end_line": item["end_line"],
        "revision": item.get("revision"),
        "evidence_type": item.get("evidence_type"),
        "symbol": item.get("symbol_name"),
    }


def _finding_id(
    *,
    scope: str,
    category: str,
    status: str,
    title: str,
    evidence_ids: list[str],
) -> str:
    payload = {
        "scope": scope,
        "category": category,
        "status": status,
        "title": title.casefold(),
        "evidence_ids": sorted(evidence_ids),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "find:" + hashlib.sha256(encoded).hexdigest()[:20]


def build_review_findings(
    *,
    text: str,
    evidence: list[dict[str, Any]],
    scope: str,
    generation: int,
    repo_id: int,
) -> dict[str, object]:
    allowed = {str(item["id"]): item for item in evidence}
    payload = parse_model_output(text)
    warnings: list[str] = []
    if payload is None:
        return {
            "repo_id": repo_id,
            "generation": generation,
            "scope": scope,
            "status": "insufficient_evidence",
            "findings": [],
            "citations": [],
            "warnings": [
                "The provider response was malformed and could not be parsed safely."
            ],
            "summary": _summary([]),
            "missing_context": "The provider did not return parseable structured findings.",
        }

    raw_findings = payload.get("findings")
    if not isinstance(raw_findings, list):
        return {
            "repo_id": repo_id,
            "generation": generation,
            "scope": scope,
            "status": "insufficient_evidence",
            "findings": [],
            "citations": [],
            "warnings": ["The provider response did not contain a findings list."],
            "summary": _summary([]),
            "missing_context": "No structured findings were returned.",
        }

    invalid_citations = 0
    downgraded = 0
    ignored_locations = 0
    omitted = 0
    excess_evidence = 0
    findings: dict[str, dict[str, object]] = {}
    citations: dict[str, dict[str, object]] = {}

    for raw in raw_findings[:MAX_RAW_FINDINGS]:
        if not isinstance(raw, dict):
            omitted += 1
            continue
        title = _text(raw.get("title"), MAX_TITLE_CHARS)
        explanation = _text(raw.get("explanation"), MAX_EXPLANATION_CHARS)
        if title is None and explanation is not None:
            title = explanation.splitlines()[0][:MAX_TITLE_CHARS]
        if explanation is None and title is not None:
            explanation = title
        if title is None or explanation is None:
            omitted += 1
            continue

        raw_ids = raw.get("evidence_ids")
        ids = (
            [item for item in raw_ids if isinstance(item, str)]
            if isinstance(raw_ids, list)
            else []
        )
        valid_ids: list[str] = []
        for evidence_id in ids:
            if evidence_id in allowed:
                if evidence_id not in valid_ids:
                    if len(valid_ids) < MAX_EVIDENCE_PER_FINDING:
                        valid_ids.append(evidence_id)
                    else:
                        excess_evidence += 1
            else:
                invalid_citations += 1
        if not valid_ids:
            omitted += 1
            continue

        if any(
            key in raw
            for key in ("path", "file", "file_path", "start_line", "end_line", "line")
        ):
            ignored_locations += 1

        category = str(raw.get("category", "other")).strip().casefold()
        if category not in CATEGORIES:
            category = "other"
        severity = str(raw.get("severity", "medium")).strip().casefold()
        if severity not in SEVERITIES:
            severity = "medium"
        confidence = str(raw.get("confidence", "low")).strip().casefold()
        if confidence not in CONFIDENCES:
            confidence = "low"
        status = str(raw.get("status", "potential")).strip().casefold()
        if status not in STATUSES:
            status = "potential"

        changed_support = any(
            str(allowed[evidence_id].get("evidence_type")) in _CHANGED_EVIDENCE_TYPES
            for evidence_id in valid_ids
        )
        if status == "confirmed" and not changed_support:
            status = "potential"
            downgraded += 1

        primary = allowed[valid_ids[0]]
        finding_id = _finding_id(
            scope=scope,
            category=category,
            status=status,
            title=title,
            evidence_ids=valid_ids,
        )
        if finding_id in findings:
            continue
        finding_citations: list[dict[str, object]] = []
        for evidence_id in valid_ids:
            citation = _citation(allowed[evidence_id])
            citations.setdefault(evidence_id, citation)
            finding_citations.append(citation)
        findings[finding_id] = {
            "id": finding_id,
            "category": category,
            "severity": severity,
            "confidence": confidence,
            "status": status,
            "title": title,
            "explanation": explanation,
            "why_it_matters": _text(raw.get("why_it_matters"), MAX_WHY_CHARS),
            "remediation": _text(raw.get("remediation"), MAX_REMEDIATION_CHARS),
            "path": primary.get("path"),
            "start_line": primary.get("start_line"),
            "end_line": primary.get("end_line"),
            "revision": primary.get("revision"),
            "evidence_ids": valid_ids,
            "citations": finding_citations,
        }

    ordered = sorted(
        findings.values(),
        key=lambda item: (
            _SEVERITY_ORDER.get(str(item["severity"]), 9),
            _STATUS_ORDER.get(str(item["status"]), 9),
            -_confidence_rank(str(item["confidence"])),
            str(item["title"]).casefold(),
            str(item["id"]),
        ),
    )
    if len(ordered) > MAX_FINDINGS:
        omitted += len(ordered) - MAX_FINDINGS
        ordered = ordered[:MAX_FINDINGS]

    if invalid_citations:
        warnings.append(
            f"Removed {invalid_citations} citation(s) that were not in the supplied review evidence."
        )
    if downgraded:
        warnings.append(
            f"Downgraded {downgraded} finding(s) from confirmed to potential because they did not cite changed source evidence."
        )
    if ignored_locations:
        warnings.append(
            f"Ignored model-supplied location fields on {ignored_locations} finding(s); backend evidence locations were used."
        )
    if excess_evidence:
        warnings.append(
            f"Removed {excess_evidence} excess evidence reference(s) beyond the per-finding limit."
        )
    if omitted:
        warnings.append(f"Omitted {omitted} unsupported or malformed finding(s).")

    missing = _text(payload.get("missing_context"), MAX_MISSING_CHARS)
    status = "reviewed" if ordered else "no_findings"
    if not ordered:
        warnings.append(
            "The provider returned no finding supported by a valid evidence ID."
        )
    return {
        "repo_id": repo_id,
        "generation": generation,
        "scope": scope,
        "status": status,
        "findings": ordered,
        "citations": sorted(citations.values(), key=lambda item: str(item["evidence_id"])),
        "warnings": warnings,
        "summary": _summary(ordered),
        "missing_context": missing,
    }


def _confidence_rank(value: str) -> int:
    return {"high": 3, "medium": 2, "low": 1}.get(value, 0)


def _summary(findings: list[dict[str, object]]) -> dict[str, object]:
    severities = {key: 0 for key in _SEVERITY_ORDER}
    statuses = {key: 0 for key in _STATUS_ORDER}
    categories: dict[str, int] = {}
    for item in findings:
        severity = str(item["severity"])
        status = str(item["status"])
        category = str(item["category"])
        severities[severity] = severities.get(severity, 0) + 1
        statuses[status] = statuses.get(status, 0) + 1
        categories[category] = categories.get(category, 0) + 1
    return {
        "total": len(findings),
        "by_severity": severities,
        "by_status": statuses,
        "by_category": categories,
    }
