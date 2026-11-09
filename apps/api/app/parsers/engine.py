"""Parsing entry point with exception isolation."""

from __future__ import annotations

import logging

from app.parsers.base import ParseResult
from app.parsers.registry import adapter_for

logger = logging.getLogger(__name__)


def parse_source(language: str, source: bytes) -> ParseResult:
    adapter = adapter_for(language)
    if adapter is None:
        return ParseResult(
            language=language,
            error=f"Unsupported language '{language}'.",
        )

    try:
        return adapter.parse(source)
    except Exception as exc:  # pragma: no cover - defensive; adapters are pure
        logger.exception(
            "parser_failed",
            extra={"event": "parser_failed", "language": language, "error": str(exc)},
        )
        return ParseResult(
            language=language,
            error=f"Parser error: {type(exc).__name__}: {exc}",
        )
