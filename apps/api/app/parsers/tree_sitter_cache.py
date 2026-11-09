"""Thread-local Tree-sitter parser cache.

Adapters share this module; the registry imports adapters, so the cache must not
import them back.
"""

from __future__ import annotations

import threading

from tree_sitter_language_pack import get_parser

GRAMMAR_BY_LANGUAGE = {
    "python": "python",
    "javascript": "javascript",
    "typescript": "typescript",
    "tsx": "tsx",
}

_local = threading.local()


def parser_for(language: str):
    """Return a parser cached per thread (Tree-sitter parsers are not thread-safe)."""
    grammar = GRAMMAR_BY_LANGUAGE[language]
    cache: dict[str, object] | None = getattr(_local, "parsers", None)
    if cache is None:
        cache = {}
        _local.parsers = cache

    parser = cache.get(grammar)
    if parser is None:
        parser = get_parser(grammar)
        cache[grammar] = parser
    return parser
