"""Language-agnostic parser contract and source-location helpers.

Adapters return plain dataclasses; nothing here imports FastAPI or SQLite, so
the parsing layer can be tested with bytes in and structures out.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Protocol

MAX_SIGNATURE_CHARS = 200
MAX_DOC_CHARS = 2_000
MAX_PARAMETERS = 64
MAX_CALL_TEXT_CHARS = 200


@dataclass(slots=True)
class ParsedSymbol:
    name: str
    qualname: str
    kind: str
    start_line: int
    start_col: int
    end_line: int
    end_col: int
    signature: str
    is_exported: bool = False
    visibility: str = "public"
    doc: str | None = None
    parameters: tuple[str, ...] = ()
    parent_qualname: str | None = None
    parent_index: int | None = None


@dataclass(slots=True)
class ParsedImport:
    module: str
    imported_name: str | None
    alias: str | None
    import_type: str
    is_type_only: bool
    line: int
    col: int
    kind: str = "imports"


@dataclass(slots=True)
class ParsedCall:
    """One syntactic call site, before repository-level resolution.

    ``caller_index`` points at the enclosing symbol in ``ParseResult.symbols``.
    Module-level calls keep ``None`` and are not turned into call edges because
    they have no function caller. ``callee_text`` is the source spelling (for
    example ``self.find``); ``callee_name`` is the final identifier.
    """

    callee_name: str
    callee_text: str
    qualifier: str | None
    call_type: str
    line: int
    col: int
    caller_index: int | None


@dataclass(slots=True)
class ParseResult:
    language: str
    symbols: list[ParsedSymbol] = field(default_factory=list)
    imports: list[ParsedImport] = field(default_factory=list)
    calls: list[ParsedCall] = field(default_factory=list)
    has_syntax_errors: bool = False
    error: str | None = None


class SourceAdapter(Protocol):
    language: str
    extensions: tuple[str, ...]

    def parse(self, source: bytes) -> ParseResult: ...


class SourceContext:
    """Source bytes plus a fast byte-offset → (line, column) converter.

    Tree-sitter points use 0-based rows and byte columns. Stored locations are
    1-based lines and 1-based character columns so the UI can use them directly.
    """

    __slots__ = ("source", "_line_starts")

    def __init__(self, source: bytes) -> None:
        self.source = source
        starts = [0]
        index = source.find(b"\n")
        while index != -1:
            starts.append(index + 1)
            index = source.find(b"\n", index + 1)
        self._line_starts = starts

    def text(self, node) -> str:
        return self.source[node.start_byte : node.end_byte].decode("utf-8", "replace")

    def position(self, byte_offset: int) -> tuple[int, int]:
        row = bisect_right(self._line_starts, byte_offset) - 1
        line_start = self._line_starts[row]
        column = len(self.source[line_start:byte_offset].decode("utf-8", "replace")) + 1
        return row + 1, column

    def span(self, node) -> tuple[int, int, int, int]:
        start_line, start_col = self.position(node.start_byte)
        end_line, end_col = self.position(node.end_byte)
        return start_line, start_col, end_line, end_col

    def signature(self, node) -> str:
        first_line = self.text(node).strip().splitlines()
        line = first_line[0].strip() if first_line else ""
        return line[:MAX_SIGNATURE_CHARS]

    def slice_text(self, start_byte: int, end_byte: int) -> str:
        return self.source[start_byte:end_byte].decode("utf-8", "replace")


def string_value(node, context: SourceContext) -> str:
    """Strip the surrounding quotes from a string literal node."""
    raw = context.text(node).strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {'"', "'", "`"}:
        return raw[1:-1]
    return raw


def docstring_from_block(block, context: SourceContext) -> str | None:
    if block is None:
        return None
    for child in block.named_children:
        if child.type != "string":
            continue
        content = extract_string_content(context.text(child))
        return content[:MAX_DOC_CHARS] if content else None
    return None


def extract_string_content(raw: str) -> str | None:
    text = raw.strip()
    for quote in ('"""', "'''", '"', "'"):
        if text.startswith(quote) and text.endswith(quote) and len(text) >= len(quote) * 2:
            return text[len(quote) : -len(quote)].strip()
    return None


def clamp_parameters(values: list[str]) -> tuple[str, ...]:
    return tuple(values[:MAX_PARAMETERS])
