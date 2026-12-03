"""Validated Markdown and JSON export for completed review reports."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.ai.review_evidence import review_evidence_id
from app.ai.review_report_store import StoredReviewReport
from app.core.errors import AppError
from app.core.paths import resolve_within_root
from app.core.security import contains_secret_patterns
from app.git.paths import normalize_git_path
from app.services.repos import get_repository_row

SCHEMA_VERSION = "1.0"
MAX_REPORT_CHARS = 500_000
MAX_REPORT_FINDINGS = 20
MAX_REPORT_CHANGED_FILES = 20
MAX_REPORT_SYMBOLS = 200
MAX_REPORT_CHAINS = 20
MAX_REPORT_TESTS = 20

_SEVERITIES = ("critical", "high", "medium", "low", "info")
_STATUSES = ("confirmed", "potential", "recommendation")
_CATEGORIES = frozenset(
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
_CONFIDENCES = frozenset({"high", "medium", "low"})


def _safe_path(root: Path, raw: object) -> str:
    if not isinstance(raw, str) or not raw:
        raise AppError(
            "The review report contained an invalid source reference.",
            code="review_report_invalid",
            status_code=409,
        )
    try:
        rel = normalize_git_path(raw)
        resolve_within_root(root, tuple(rel.split("/")))
    except Exception as exc:
        raise AppError(
            "The review report contained a source reference outside the repository.",
            code="review_report_invalid",
            status_code=409,
        ) from exc
    return rel


def _validate_evidence(root: Path, evidence: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    allowed: dict[str, dict[str, Any]] = {}
    for item in evidence:
        if not isinstance(item, dict):
            continue
        evidence_id = item.get("id")
        path = _safe_path(root, item.get("path"))
        start = item.get("start_line")
        end = item.get("end_line")
        revision = item.get("revision")
        relation = item.get("relation")
        if (
            not isinstance(evidence_id, str)
            or not isinstance(start, int)
            or not isinstance(end, int)
            or start < 1
            or end < start
            or revision not in {"working", "HEAD"}
            or not isinstance(relation, str)
        ):
            raise AppError(
                "The review report contained invalid evidence metadata.",
                code="review_report_invalid",
                status_code=409,
            )
        expected = review_evidence_id(
            relation=relation,
            revision=revision,
            path=path,
            start_line=start,
            end_line=end,
        )
        if expected != evidence_id:
            raise AppError(
                "The review report contained an inconsistent evidence identifier.",
                code="review_report_invalid",
                status_code=409,
            )
        allowed[evidence_id] = item
    return allowed


def _validate_citation(
    root: Path, citation: dict[str, Any], allowed: dict[str, dict[str, Any]]
) -> None:
    if not isinstance(citation, dict):
        raise AppError(
            "The review report contained an invalid citation.",
            code="review_report_invalid",
            status_code=409,
        )
    evidence_id = citation.get("evidence_id")
    evidence = allowed.get(evidence_id) if isinstance(evidence_id, str) else None
    if evidence is None:
        raise AppError(
            "The review report cited evidence outside the validated review.",
            code="review_report_invalid",
            status_code=409,
        )
    path = _safe_path(root, citation.get("path"))
    if (
        path != _safe_path(root, evidence.get("path"))
        or citation.get("start_line") != evidence.get("start_line")
        or citation.get("end_line") != evidence.get("end_line")
        or citation.get("revision") != evidence.get("revision")
    ):
        raise AppError(
            "The review report citation did not match its evidence.",
            code="review_report_invalid",
            status_code=409,
        )


def validate_report(
    connection: Any, record: StoredReviewReport
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    repository = get_repository_row(connection, record.repo_id)
    root = Path(str(repository["root_path"])).resolve()
    if os.path.normcase(str(root)) != record.root_path:
        raise AppError(
            "Review report was not found for this repository.",
            code="review_report_not_found",
            status_code=404,
        )
    result = record.result
    context = record.review_context
    if result.get("repo_id") != record.repo_id:
        raise AppError(
            "The review report does not belong to this repository.",
            code="review_report_invalid",
            status_code=409,
        )
    allowed = _validate_evidence(root, list(context.get("evidence", []) or []))

    findings = result.get("findings", [])
    if not isinstance(findings, list) or len(findings) > MAX_REPORT_FINDINGS:
        raise AppError(
            "The review report contains too many findings.",
            code="review_report_invalid",
            status_code=413,
        )
    for finding in findings:
        if not isinstance(finding, dict):
            raise AppError(
                "The review report contained a malformed finding.",
                code="review_report_invalid",
                status_code=409,
            )
        if finding.get("status") not in _STATUSES or finding.get("severity") not in _SEVERITIES:
            raise AppError(
                "The review report contained an unsupported finding classification.",
                code="review_report_invalid",
                status_code=409,
            )
        if (
            finding.get("category") not in _CATEGORIES
            or finding.get("confidence") not in _CONFIDENCES
        ):
            raise AppError(
                "The review report contained an unsupported finding category or confidence.",
                code="review_report_invalid",
                status_code=409,
            )
        if not isinstance(finding.get("title"), str) or not isinstance(
            finding.get("explanation"), str
        ):
            raise AppError(
                "The review report contained a malformed finding.",
                code="review_report_invalid",
                status_code=409,
            )
        evidence_ids = finding.get("evidence_ids")
        if not isinstance(evidence_ids, list) or not evidence_ids:
            raise AppError(
                "The review report contained a finding without evidence.",
                code="review_report_invalid",
                status_code=409,
            )
        for evidence_id in evidence_ids:
            if evidence_id not in allowed:
                raise AppError(
                    "The review report cited evidence outside the validated review.",
                    code="review_report_invalid",
                    status_code=409,
                )
        primary = allowed[evidence_ids[0]]
        if (
            _safe_path(root, finding.get("path")) != _safe_path(root, primary.get("path"))
            or finding.get("start_line") != primary.get("start_line")
            or finding.get("end_line") != primary.get("end_line")
            or finding.get("revision") != primary.get("revision")
        ):
            raise AppError(
                "The review report finding location did not match its evidence.",
                code="review_report_invalid",
                status_code=409,
            )
        citations = finding.get("citations", [])
        if not isinstance(citations, list):
            raise AppError(
                "The review report contained malformed finding citations.",
                code="review_report_invalid",
                status_code=409,
            )
        for citation in citations:
            _validate_citation(root, citation, allowed)

    for citation in result.get("citations", []) or []:
        _validate_citation(root, citation, allowed)

    for file in context.get("changed_files", []) or []:
        if isinstance(file, dict):
            _safe_path(root, file.get("path"))
            old_path = file.get("old_path")
            if old_path:
                _safe_path(root, old_path)
    for symbol in context.get("changed_symbols", []) or []:
        if isinstance(symbol, dict):
            if symbol.get("path"):
                _safe_path(root, symbol.get("path"))
            if symbol.get("old_path"):
                _safe_path(root, symbol.get("old_path"))
    impact = context.get("impact", {}) if isinstance(context.get("impact"), dict) else {}
    for item in [
        *(impact.get("direct_dependents", []) or []),
        *(impact.get("indirect_dependents", []) or []),
    ]:
        if isinstance(item, dict):
            _safe_path(root, item.get("path"))
    for test in impact.get("suggested_tests", []) or []:
        if isinstance(test, dict):
            _safe_path(root, test.get("path"))
    for chain in impact.get("dependency_chains", []) or []:
        if not isinstance(chain, dict):
            continue
        _safe_path(root, chain.get("seed_path"))
        _safe_path(root, chain.get("dependent_path"))
        for part in chain.get("chain", []) or []:
            _safe_path(root, part)
    for group in impact.get("cycle_groups", []) or []:
        if isinstance(group, list):
            for part in group:
                _safe_path(root, part)
    freshness = context.get("freshness", {}) if isinstance(context.get("freshness"), dict) else {}
    for stale in freshness.get("stale_files", []) or []:
        if isinstance(stale, dict):
            _safe_path(root, stale.get("path"))

    report_warnings: list[str] = []
    current_generation = int(repository["index_generation"])
    if int(result.get("generation", 0)) != current_generation:
        report_warnings.append(
            "The repository index has changed since this review. The report preserves the reviewed snapshot."
        )
    warnings = [
        *(result.get("warnings", []) or []),
        *(context.get("warnings", []) or []),
        *report_warnings,
    ]
    return result, context, list(dict.fromkeys(str(item) for item in warnings))


def _escape_html(text: str) -> str:
    """Model/path text must never become raw HTML in a Markdown viewer."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _cell(value: object) -> str:
    text = "" if value is None else _escape_html(str(value))
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _code(value: object) -> str:
    text = "" if value is None else _escape_html(str(value))
    return "`" + text.replace("`", "\\`") + "`"


def _heading(value: object) -> str:
    text = "" if value is None else _escape_html(str(value))
    return text.replace("\r", " ").replace("\n", " ").strip()


def build_report(
    connection: Any, record: StoredReviewReport
) -> tuple[dict[str, Any], str]:
    repository = get_repository_row(connection, record.repo_id)
    result, context, warnings = validate_report(connection, record)
    root = Path(str(repository["root_path"])).resolve()

    changed_files = []
    for file in (context.get("changed_files", []) or [])[:MAX_REPORT_CHANGED_FILES]:
        if not isinstance(file, dict):
            continue
        analysis = file.get("symbol_analysis") if isinstance(file.get("symbol_analysis"), dict) else {}
        changed_files.append(
            {
                "path": _safe_path(root, file.get("path")),
                "old_path": _safe_path(root, file["old_path"]) if file.get("old_path") else None,
                "change_type": file.get("change_type"),
                "staged": bool(file.get("staged")),
                "unstaged": bool(file.get("unstaged")),
                "untracked": bool(file.get("untracked")),
                "binary": bool(file.get("binary")),
                "indexed": bool(file.get("indexed")),
                "symbol_analysis_status": analysis.get("status"),
                "symbol_analysis_reason": analysis.get("reason"),
                "symbol_counts": analysis.get("counts", {}),
            }
        )

    changed_symbols = []
    for symbol in (context.get("changed_symbols", []) or [])[:MAX_REPORT_SYMBOLS]:
        if not isinstance(symbol, dict):
            continue
        changed_symbols.append(
            {
                "path": _safe_path(root, symbol["path"]) if symbol.get("path") else None,
                "old_path": _safe_path(root, symbol["old_path"]) if symbol.get("old_path") else None,
                "name": symbol.get("name"),
                "qualname": symbol.get("qualname"),
                "kind": symbol.get("kind"),
                "change": symbol.get("change"),
                "start_line": symbol.get("start_line"),
                "end_line": symbol.get("end_line"),
                "ambiguous": bool(symbol.get("ambiguous")),
            }
        )

    impact = context.get("impact", {}) if isinstance(context.get("impact"), dict) else {}
    dependency_impact = {
        "direct_dependents": [
            _dependent(item)
            for item in (impact.get("direct_dependents", []) or [])[:20]
            if isinstance(item, dict)
        ],
        "indirect_dependents": [
            _dependent(item)
            for item in (impact.get("indirect_dependents", []) or [])[:20]
            if isinstance(item, dict)
        ],
        "dependency_chains": [
            _chain(item)
            for item in (impact.get("dependency_chains", []) or [])[:MAX_REPORT_CHAINS]
            if isinstance(item, dict)
        ],
        "cycle_groups": [
            [str(part) for part in group]
            for group in (impact.get("cycle_groups", []) or [])
            if isinstance(group, list)
        ],
    }
    suggested_tests = [
        {
            "path": _safe_path(root, item.get("path")),
            "evidence": item.get("evidence"),
            "reasons": [str(reason) for reason in item.get("reasons", []) or []],
            "confidence": item.get("confidence"),
            "direct": bool(item.get("direct")),
            "depth": item.get("depth"),
            "dependency_chain": [str(part) for part in item.get("dependency_chain", []) or []],
        }
        for item in (impact.get("suggested_tests", []) or [])[:MAX_REPORT_TESTS]
        if isinstance(item, dict)
    ]

    freshness = context.get("freshness", {}) if isinstance(context.get("freshness"), dict) else {}
    symbols_truncated = len(context.get("changed_symbols", []) or []) > MAX_REPORT_SYMBOLS
    if symbols_truncated:
        warnings.append(
            f"Changed symbols were truncated to the first {MAX_REPORT_SYMBOLS} entries."
        )
    truncated = bool(
        context.get("evidence_truncated")
        or context.get("changed_files_truncated")
        or symbols_truncated
        or any("truncated" in warning.casefold() for warning in warnings)
    )
    partial = bool(
        truncated
        or freshness.get("state") not in {None, "current"}
        or result.get("status") not in {"reviewed", "no_findings"}
        or int(result.get("generation", 0)) != int(repository["index_generation"])
    )
    findings = result.get("findings", []) or []
    report = {
        "schema_version": SCHEMA_VERSION,
        "report": {
            "report_id": record.report_id,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "reviewed_at": record.created_at,
            "status": result.get("status"),
            "partial": partial,
            "truncated": truncated,
        },
        "repository": {
            "id": record.repo_id,
            "name": repository["name"],
        },
        "git": {
            "branch": (result.get("git") or {}).get("branch"),
            "head": (result.get("git") or {}).get("head"),
            "head_short": (result.get("git") or {}).get("head_short"),
            "detached": (result.get("git") or {}).get("detached"),
            "empty_repo": (result.get("git") or {}).get("empty_repo"),
            "base_revision": (result.get("git") or {}).get("base_revision"),
        },
        "review": {
            "scope": result.get("scope"),
            "status": result.get("status"),
            "generation": result.get("generation"),
            "preview_hash": result.get("preview_hash"),
            "context": result.get("context", {}),
            "summary_context": result.get("summary_context", {}),
        },
        "changed_files": changed_files,
        "changed_symbols": changed_symbols,
        "summary": result.get("summary", {}),
        "findings": findings,
        "citations": result.get("citations", []),
        "dependency_impact": dependency_impact,
        "suggested_tests": suggested_tests,
        "freshness": {
            "state": freshness.get("state"),
            "message": freshness.get("message"),
            "generation": freshness.get("generation"),
            "content_verified": freshness.get("content_verified"),
            "verified_files": freshness.get("verified_files"),
            "total_indexed_files": freshness.get("total_indexed_files"),
            "stale_count": freshness.get("stale_count"),
            "stale_files": freshness.get("stale_files", []),
            "truncated": freshness.get("truncated"),
        },
        "warnings": warnings,
        "limitations": result.get("limitations", []),
    }
    return report, _render_markdown(report)


def _dependent(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": item.get("path"),
        "depth": item.get("depth"),
        "direct": item.get("direct"),
        "confidence": item.get("confidence"),
        "relationship": item.get("relationship"),
        "dependency_chain": [str(part) for part in item.get("dependency_chain", []) or []],
    }


def _chain(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "seed_path": item.get("seed_path"),
        "dependent_path": item.get("dependent_path"),
        "chain": [str(part) for part in item.get("chain", []) or []],
        "depth": item.get("depth"),
        "confidence": item.get("confidence"),
        "relationship": item.get("relationship"),
    }


def _render_markdown(report: dict[str, Any]) -> str:
    repo = report["repository"]
    git = report["git"]
    review = report["review"]
    freshness = report["freshness"]
    summary = report["summary"] or {}
    lines: list[str] = [
        f"# RepoAtlas Review Report — {_heading(repo['name'])}",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Report ID | {_code(report['report']['report_id'])} |",
        f"| Generated | {_cell(report['report']['generated_at'])} |",
        f"| Reviewed | {_cell(report['report']['reviewed_at'])} |",
        f"| Repository | {_cell(repo['name'])} (id {repo['id']}) |",
        f"| Review status | {_cell(report['report']['status'])} |",
        f"| Scope | {_cell(review.get('scope'))} |",
        f"| Branch | {_cell(git.get('branch'))} |",
        f"| HEAD | {_cell(git.get('head'))} |",
        f"| Base revision | {_cell(git.get('base_revision'))} |",
        f"| Index freshness | {_cell(freshness.get('state'))} |",
        f"| Partial | {_cell(report['report']['partial'])} |",
        f"| Truncated | {_cell(report['report']['truncated'])} |",
        "",
        "## Review summary",
        "",
        f"- Changed files: {len(report['changed_files'])}",
        f"- Changed symbols: {len(report['changed_symbols'])}",
        f"- Findings: {summary.get('total', len(report['findings']))}",
        f"- Direct dependents: {(review.get('summary_context') or {}).get('direct_dependents', 0)}",
        f"- Transitive dependents: {(review.get('summary_context') or {}).get('indirect_dependents', 0)}",
        f"- Suggested tests: {len(report['suggested_tests'])}",
        "",
    ]
    severity_counts = summary.get("by_severity", {}) if isinstance(summary, dict) else {}
    if severity_counts:
        lines.extend(
            [
                "| Severity | Findings |",
                "| --- | ---: |",
                *[
                    f"| {_cell(severity.title())} | {int(severity_counts.get(severity, 0))} |"
                    for severity in _SEVERITIES
                ],
                "",
            ]
        )

    lines.extend(["## Changed files", ""])
    if report["changed_files"]:
        lines.extend(
            [
                "| Path | Old path | Change | Staged | Unstaged | Untracked | Indexed | Symbols |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |",
                *[
                    "| "
                    + " | ".join(
                        (
                            _code(file["path"]),
                            _code(file.get("old_path") or ""),
                            _cell(file["change_type"]),
                            _cell(file["staged"]),
                            _cell(file["unstaged"]),
                            _cell(file["untracked"]),
                            _cell(file["indexed"]),
                            _cell((file.get("symbol_counts") or {}).get("total", 0)),
                        )
                    )
                    + " |"
                    for file in report["changed_files"]
                ],
                "",
            ]
        )
    else:
        lines.extend(["No changed files were included in this review report.", ""])

    lines.extend(["## Changed symbols", ""])
    if report["changed_symbols"]:
        lines.extend(
            [
                "| Symbol | Kind | Change | Path | Lines | Ambiguous |",
                "| --- | --- | --- | --- | --- | --- |",
                *[
                    "| "
                    + " | ".join(
                        (
                            _code(symbol.get("qualname") or symbol.get("name")),
                            _cell(symbol.get("kind")),
                            _cell(symbol.get("change")),
                            _code(symbol.get("path") or symbol.get("old_path")),
                            f"{_cell(symbol.get('start_line'))}-{_cell(symbol.get('end_line'))}",
                            _cell(symbol.get("ambiguous")),
                        )
                    )
                    + " |"
                    for symbol in report["changed_symbols"]
                ],
                "",
            ]
        )
    else:
        lines.extend(["No changed symbols were available for this review.", ""])

    lines.extend(["## Findings", ""])
    if not report["findings"]:
        lines.extend(
            [
                "No evidence-backed findings were returned for this review.",
                "",
                f"Status: {_cell(report['report']['status'])}.",
                "",
            ]
        )
    else:
        for severity in _SEVERITIES:
            items = [item for item in report["findings"] if item.get("severity") == severity]
            if not items:
                continue
            lines.extend([f"### {severity.title()}", ""])
            for finding in items:
                lines.extend(
                    [
                        f"#### {_heading(finding.get('title'))}",
                        "",
                        f"- Status: **{_cell(finding.get('status'))}**",
                        f"- Category: {_cell(finding.get('category'))}",
                        f"- Confidence: {_cell(finding.get('confidence'))}",
                        f"- Location: {_code(finding.get('path'))} lines "
                        f"{_cell(finding.get('start_line'))}-{_cell(finding.get('end_line'))} "
                        f"({_cell(finding.get('revision'))})",
                        "",
                        _cell(finding.get("explanation")),
                        "",
                    ]
                )
                if finding.get("why_it_matters"):
                    lines.extend(
                        [f"**Why it matters:** {_cell(finding['why_it_matters'])}", ""]
                    )
                if finding.get("remediation"):
                    lines.extend([f"**Remediation:** {_cell(finding['remediation'])}", ""])
                lines.extend(["Evidence:", ""])
                for citation in finding.get("citations", []) or []:
                    lines.append(
                        f"- {_code(citation.get('evidence_id'))} — "
                        f"{_code(citation.get('path'))} lines "
                        f"{_cell(citation.get('start_line'))}-{_cell(citation.get('end_line'))} "
                        f"({_cell(citation.get('revision'))})"
                    )
                lines.append("")

    lines.extend(["## Dependency impact", ""])
    dep = report["dependency_impact"]
    lines.append(
        f"Direct dependents: {len(dep.get('direct_dependents', []))}; "
        f"transitive dependents: {len(dep.get('indirect_dependents', []))}."
    )
    lines.append("")
    if dep.get("dependency_chains"):
        lines.append("Dependency chains:")
        lines.append("")
        for chain in dep["dependency_chains"]:
            lines.append(
                f"- {_code(chain.get('seed_path'))} → "
                + " → ".join(_code(part) for part in chain.get("chain", []))
                + f" ({_cell(chain.get('confidence'))})"
            )
        lines.append("")

    lines.extend(["## Suggested tests", ""])
    if report["suggested_tests"]:
        for test in report["suggested_tests"]:
            lines.append(
                f"- {_code(test.get('path'))} — {_cell(test.get('evidence'))} "
                f"({_cell(test.get('confidence'))})"
            )
            for reason in test.get("reasons", []):
                lines.append(f"  - {_cell(reason)}")
        lines.append("")
    else:
        lines.extend(["No test suggestions were produced.", ""])

    lines.extend(
        [
            "## Freshness",
            "",
            f"- State: {_cell(freshness.get('state'))}",
            f"- Message: {_cell(freshness.get('message'))}",
            f"- Content verified: {_cell(freshness.get('content_verified'))}",
            f"- Verified files: {_cell(freshness.get('verified_files'))} / "
            f"{_cell(freshness.get('total_indexed_files'))}",
            "",
        ]
    )
    stale = freshness.get("stale_files", []) or []
    if stale:
        lines.append("Stale files:")
        lines.append("")
        for item in stale[:20]:
            lines.append(
                f"- {_code(item.get('path'))} — {_cell(item.get('reason'))} "
                f"({_cell(', '.join(item.get('components', []) or []))})"
            )
        lines.append("")

    lines.extend(["## Warnings", ""])
    if report["warnings"]:
        lines.extend(f"- {_cell(item)}" for item in report["warnings"])
    else:
        lines.append("No warnings.")
    lines.extend(["", "## Limitations", ""])
    if report["limitations"]:
        lines.extend(f"- {_cell(item)}" for item in report["limitations"])
    else:
        lines.append("No additional limitations were returned.")
    lines.append("")
    return "\n".join(lines)


def report_filename(repository_name: object, report_id: str, fmt: str) -> str:
    raw = str(repository_name or "repository")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-._") or "repository"
    safe = safe[:60]
    return f"repoatlas-review-{safe}-{report_id[:12]}.{fmt}"


def export_report(
    connection: Any, record: StoredReviewReport, fmt: str
) -> tuple[str, str, str]:
    report, markdown = build_report(connection, record)
    if fmt == "json":
        content = json.dumps(
            report, sort_keys=True, indent=2, ensure_ascii=False
        )
        media_type = "application/json; charset=utf-8"
        extension = "json"
    else:
        content = markdown
        media_type = "text/markdown; charset=utf-8"
        extension = "md"
    if len(content) > MAX_REPORT_CHARS:
        raise AppError(
            "The review report exceeds the maximum export size.",
            code="review_report_too_large",
            status_code=413,
        )
    if contains_secret_patterns(content):
        raise AppError(
            "The review report contains credential-shaped content and was not exported.",
            code="review_report_sensitive",
            status_code=403,
        )
    filename = report_filename(
        get_repository_row(connection, record.repo_id)["name"],
        record.report_id,
        extension,
    )
    return content, media_type, filename
