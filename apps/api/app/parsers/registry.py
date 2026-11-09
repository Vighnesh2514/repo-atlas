"""Adapter registry."""

from __future__ import annotations

from app.parsers.base import SourceAdapter
from app.parsers.javascript_adapter import JavaScriptAdapter
from app.parsers.python_adapter import PythonAdapter
from app.parsers.typescript_adapter import TypeScriptAdapter

_ADAPTERS: dict[str, SourceAdapter] = {
    "python": PythonAdapter(),
    "javascript": JavaScriptAdapter(),
    "typescript": TypeScriptAdapter(tsx=False),
    "tsx": TypeScriptAdapter(tsx=True),
}


def adapter_for(language: str | None) -> SourceAdapter | None:
    if language is None:
        return None
    return _ADAPTERS.get(language)


def supported_languages() -> tuple[str, ...]:
    return tuple(_ADAPTERS)
