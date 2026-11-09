"""TypeScript extraction. Reuses the ECMAScript walker and adds TS declarations."""

from __future__ import annotations

from app.parsers.base import ParseResult, ParsedImport, ParsedSymbol, SourceContext
from app.parsers.javascript_adapter import ECMAScriptAdapter, _accessibility


class TypeScriptAdapter(ECMAScriptAdapter):
    def __init__(self, *, tsx: bool) -> None:
        self.tsx = tsx
        self.language = "tsx" if tsx else "typescript"
        self.grammar = "tsx" if tsx else "typescript"
        self.extensions = (".tsx",) if tsx else (".ts", ".mts", ".cts")

    def parse(self, source: bytes) -> ParseResult:
        return super().parse(source)

    def _handle_extra(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        imports: list[ParsedImport],
        local_exports: list[str],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        exported: bool,
    ) -> bool:
        if node.type == "interface_declaration":
            self._add_interface(
                node,
                context,
                symbols,
                parent_index=parent_index,
                parent_qualname=parent_qualname,
                exported=exported,
            )
            return True
        if node.type == "type_alias_declaration":
            self._add_named(
                node,
                context,
                symbols,
                kind="type_alias",
                parent_index=parent_index,
                parent_qualname=parent_qualname,
                exported=exported,
            )
            return True
        if node.type == "enum_declaration":
            self._add_named(
                node,
                context,
                symbols,
                kind="enum",
                parent_index=parent_index,
                parent_qualname=parent_qualname,
                exported=exported,
            )
            return True
        if node.type == "internal_module":
            self._add_namespace(
                node,
                context,
                symbols,
                imports,
                local_exports,
                parent_index=parent_index,
                parent_qualname=parent_qualname,
                exported=exported,
            )
            return True
        return False

    def _add_named(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        kind: str,
        parent_index: int | None,
        parent_qualname: str | None,
        exported: bool,
    ) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = context.text(name_node)
        qualname = f"{parent_qualname}.{name}" if parent_qualname else name
        start_line, start_col, end_line, end_col = context.span(node)
        symbols.append(
            ParsedSymbol(
                name=name,
                qualname=qualname,
                kind=kind,
                start_line=start_line,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                signature=context.signature(node),
                is_exported=exported,
                visibility=_accessibility(node, name),
                parent_qualname=parent_qualname,
                parent_index=parent_index,
            )
        )

    def _add_interface(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        exported: bool,
    ) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = context.text(name_node)
        qualname = f"{parent_qualname}.{name}" if parent_qualname else name
        body = node.child_by_field_name("body")
        start_line, start_col, end_line, end_col = context.span(node)
        index = len(symbols)
        symbols.append(
            ParsedSymbol(
                name=name,
                qualname=qualname,
                kind="interface",
                start_line=start_line,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                signature=context.signature(node),
                is_exported=exported,
                visibility=_accessibility(node, name),
                parent_qualname=parent_qualname,
                parent_index=parent_index,
            )
        )
        if body is not None:
            self._visit_class_members(
                body,
                context,
                symbols,
                parent_index=index,
                parent_qualname=qualname,
            )

    def _add_namespace(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        imports: list[ParsedImport],
        local_exports: list[str],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        exported: bool,
    ) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = context.text(name_node)
        qualname = f"{parent_qualname}.{name}" if parent_qualname else name
        body = node.child_by_field_name("body")
        start_line, start_col, end_line, end_col = context.span(node)
        index = len(symbols)
        symbols.append(
            ParsedSymbol(
                name=name,
                qualname=qualname,
                kind="module",
                start_line=start_line,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                signature=context.signature(node),
                is_exported=exported,
                visibility=_accessibility(node, name),
                parent_qualname=parent_qualname,
                parent_index=parent_index,
            )
        )
        if body is not None:
            self._visit_container(
                body,
                context,
                symbols,
                imports,
                local_exports,
                parent_index=index,
                parent_qualname=qualname,
                parent_kind="module",
                exported=False,
                in_function=False,
            )
