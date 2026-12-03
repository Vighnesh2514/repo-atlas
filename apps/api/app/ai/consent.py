"""Repository-specific AI consent stored in the existing ``settings`` table.

Only provider/model/fingerprint/timestamp metadata is stored. No source code,
prompt, API key or provider endpoint is persisted.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from app.ai.config import AIConfig
from app.core.errors import AppError

_CONSENT_VERSION = 1


def consent_key(repo_id: int) -> str:
    return f"ai_consent:{int(repo_id)}"


@dataclass(frozen=True, slots=True)
class ConsentRecord:
    repo_id: int
    provider: str
    model: str
    config_fingerprint: str
    consented_at: str


def _ensure_repository(connection: sqlite3.Connection, repo_id: int) -> None:
    row = connection.execute("SELECT id FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if row is None:
        raise AppError("Repository not found.", code="repository_not_found", status_code=404)


def _parse_record(repo_id: int, raw: str) -> ConsentRecord | None:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    provider = value.get("provider")
    model = value.get("model")
    fingerprint = value.get("config_fingerprint")
    consented_at = value.get("consented_at")
    if not all(isinstance(item, str) for item in (provider, model, fingerprint, consented_at)):
        return None
    if value.get("version") != _CONSENT_VERSION:
        return None
    return ConsentRecord(
        repo_id=repo_id,
        provider=provider,
        model=model,
        config_fingerprint=fingerprint,
        consented_at=consented_at,
    )


def get_consent(connection: sqlite3.Connection, repo_id: int) -> ConsentRecord | None:
    row = connection.execute(
        "SELECT value_json FROM settings WHERE key = ?", (consent_key(repo_id),)
    ).fetchone()
    if row is None:
        return None
    return _parse_record(repo_id, str(row["value_json"]))


def consent_view(
    connection: sqlite3.Connection, repo_id: int, config: AIConfig
) -> dict[str, object]:
    _ensure_repository(connection, repo_id)
    record = get_consent(connection, repo_id)
    current = bool(record and record.config_fingerprint == config.fingerprint)
    return {
        "consented": record is not None,
        "consent_current": current,
        "consent_required": config.enabled and config.configured and not current,
        "consented_at": record.consented_at if record is not None else None,
        "consented_provider": record.provider if record is not None else None,
        "consented_model": record.model if record is not None else None,
        "config_fingerprint": config.fingerprint,
    }


def grant_consent(
    connection: sqlite3.Connection,
    repo_id: int,
    *,
    config: AIConfig,
    config_fingerprint: str,
    acknowledge_source_transmission: bool,
) -> dict[str, object]:
    _ensure_repository(connection, repo_id)
    if not config.enabled:
        raise AppError(
            "AI is disabled. Enable it in the server environment first.",
            code="ai_disabled",
            status_code=409,
        )
    if not config.configured:
        raise AppError(
            "AI provider configuration is incomplete.",
            code="ai_not_configured",
            status_code=409,
            details={"reason": config.error or "not_configured"},
        )
    if not acknowledge_source_transmission:
        raise AppError(
            "Source-transmission acknowledgement is required.",
            code="consent_acknowledgement_required",
            status_code=400,
        )
    if config_fingerprint != config.fingerprint:
        raise AppError(
            "The provider configuration changed. Review the new preview first.",
            code="consent_fingerprint_mismatch",
            status_code=409,
        )

    consented_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "version": _CONSENT_VERSION,
        "provider": config.provider,
        "model": config.model,
        "config_fingerprint": config.fingerprint,
        "consented_at": consented_at,
    }
    connection.execute(
        """
        INSERT INTO settings (key, value_json, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
            value_json = excluded.value_json,
            updated_at = excluded.updated_at
        """,
        (
            consent_key(repo_id),
            json.dumps(payload, sort_keys=True, separators=(",", ":")),
            consented_at,
        ),
    )
    connection.commit()
    return consent_view(connection, repo_id, config)


def revoke_consent(connection: sqlite3.Connection, repo_id: int) -> None:
    _ensure_repository(connection, repo_id)
    connection.execute("DELETE FROM settings WHERE key = ?", (consent_key(repo_id),))
    connection.commit()
    # Source-derived review snapshots are no longer retained after consent is
    # revoked. The browser clears its session copy after this call succeeds.
    from app.ai.review_report_store import clear_repository_reports

    clear_repository_reports(repo_id)


def delete_consent(connection: sqlite3.Connection, repo_id: int) -> None:
    """Used by repository deletion; caller owns the transaction/commit."""
    connection.execute("DELETE FROM settings WHERE key = ?", (consent_key(repo_id),))
