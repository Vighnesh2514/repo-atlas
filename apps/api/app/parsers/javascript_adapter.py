"""JavaScript extraction via Tree-sitter.

The same walker is reused by the TypeScript adapter, which adds declaration
kinds and type-only imports.
"""

from __future__ import annotations

from app.parsers.base import (
    MAX_CALL_TEXT_CHARS,
    MAX_PARAMETERS,
    ParseResult,
    ParsedCall,
    ParsedImport,
    ParsedSymbol,
    SourceAdapter,
    SourceContext,
    clamp_parameters,
    string_value,
)
from app.parsers.tree_sitter_cache import parser_for

_FUNCTION_VALUES = {
    "arrow_function",
    "function_expression",
    "function",
    "generator_function",
}
_CONTAINER_TYPES = {
    "if_statement",
    "for_statement",
    "for_in_statement",
    "while_statement",
    "do_statement",
    "try_statement",
    "catch_clause",
    "finally_clause",
    "switch_statement",
    "switch_case",
    "switch_default",
    "labeled_statement",
}


def _is_type_token(node) -> bool:
    return any(child.type == "type" and not child.is_named for child in node.children)


def _accessibility(node, name: str) -> str:
    if name.startswith("#"):
        return "private"
    for child in node.children:
        if child.type == "accessibility_modifier":
            value = child.text.decode("utf-8", "replace").strip().lower()
            if value in {"private", "protected", "public"}:
                return value
    return "public"


def _es_parameters(parameters, context: SourceContext) -> tuple[str, ...]:
    if parameters is None:
        return ()
    values: list[str] = []
    for child in parameters.named_children:
        if child.type in {"identifier", "object_pattern", "array_pattern", "rest_pattern"}:
            values.append(context.text(child))
        elif child.type == "assignment_pattern":
            left = child.child_by_field_name("left")
            if left is not None:
                values.append(context.text(left))
        elif child.type in {"required_parameter", "optional_parameter"}:
            pattern = child.child_by_field_name("pattern")
            value = context.text(pattern) if pattern is not None else context.text(child)
            if child.type == "optional_parameter":
                value = f"{value}?"
            values.append(value)
        if len(values) >= MAX_PARAMETERS:
            break
    return clamp_parameters(values)


class ECMAScriptAdapter(SourceAdapter):
    language = "javascript"
    extensions = (".js", ".jsx", ".mjs", ".cjs")
    grammar = "javascript"

    # ------------------------------------------------------------------ parse

    def parse(self, source: bytes) -> ParseResult:
        tree = parser_for(self.grammar).parse(source)
        context = SourceContext(source)
        symbols: list[ParsedSymbol] = []
        imports: list[ParsedImport] = []
        local_exports: list[str] = []

        self._visit_container(
            tree.root_node,
            context,
            symbols,
            imports,
            local_exports,
            parent_index=None,
            parent_qualname=None,
            parent_kind="module",
            exported=False,
            in_function=False,
        )

        exported_names = set(local_exports)
        if exported_names:
            for symbol in symbols:
                if symbol.parent_index is None and (
                    symbol.name in exported_names or symbol.qualname in exported_names
                ):
                    symbol.is_exported = True

        calls = self._collect_calls(tree.root_node, context, symbols)

        return ParseResult(
            language=self.language,
            symbols=symbols,
            imports=imports,
            calls=calls,
            has_syntax_errors=bool(tree.root_node.has_error),
        )

    # --------------------------------------------------------------- traversal

    def _visit_container(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        imports: list[ParsedImport],
        local_exports: list[str],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        parent_kind: str,
        exported: bool,
        in_function: bool,
    ) -> None:
        for child in node.named_children:
            kind = child.type

            if kind == "import_statement":
                self._import_statement(child, context, imports)
            elif kind == "export_statement":
                self._export_statement(
                    child,
                    context,
                    symbols,
                    imports,
                    local_exports,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                    parent_kind=parent_kind,
                    in_function=in_function,
                )
            elif kind in {"function_declaration", "generator_function_declaration"}:
                self._add_function(
                    child,
                    context,
                    symbols,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                    parent_kind=parent_kind,
                    exported=exported,
                )
            elif kind in {"class_declaration", "abstract_class_declaration"}:
                self._add_class(
                    child,
                    context,
                    symbols,
                    imports,
                    local_exports,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                    exported=exported,
                )
            elif kind in {"lexical_declaration", "variable_declaration"}:
                self._add_variables(
                    child,
                    context,
                    symbols,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                    exported=exported,
                    in_function=in_function,
                )
            elif self._handle_extra(
                child,
                context,
                symbols,
                imports,
                local_exports,
                parent_index=parent_index,
                parent_qualname=parent_qualname,
                exported=exported,
            ):
                continue
            elif kind in _CONTAINER_TYPES:
                self._visit_container(
                    child,
                    context,
                    symbols,
                    imports,
                    local_exports,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                    parent_kind=parent_kind,
                    exported=exported,
                    in_function=in_function,
                )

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
        """Hook for the TypeScript adapter. Returns True when handled."""
        return False

    # ----------------------------------------------------------------- symbols

    def _add_function(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        parent_kind: str,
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
                kind="method" if parent_kind == "class" else "function",
                start_line=start_line,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                signature=context.signature(node),
                is_exported=exported,
                visibility=_accessibility(node, name),
                parameters=_es_parameters(node.child_by_field_name("parameters"), context),
                parent_qualname=parent_qualname,
                parent_index=parent_index,
            )
        )

        if body is not None:
            self._visit_container(
                body,
                context,
                symbols,
                [],
                [],
                parent_index=index,
                parent_qualname=qualname,
                parent_kind="function",
                exported=False,
                in_function=True,
            )

    def _add_class(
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
                kind="class",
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

    def _visit_class_members(
        self,
        body,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int,
        parent_qualname: str,
    ) -> None:
        for member in body.named_children:
            if member.type in {"method_definition", "abstract_method_signature", "method_signature"}:
                self._add_method(
                    member,
                    context,
                    symbols,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                )
            elif member.type in {"field_definition", "public_field_definition"}:
                self._add_field(
                    member,
                    context,
                    symbols,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                )
            elif member.type == "property_signature":
                self._add_field(
                    member,
                    context,
                    symbols,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                    kind="variable",
                )

    def _add_method(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int,
        parent_qualname: str,
    ) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = context.text(name_node)
        qualname = f"{parent_qualname}.{name}"
        body = node.child_by_field_name("body")
        start_line, start_col, end_line, end_col = context.span(node)
        index = len(symbols)
        symbols.append(
            ParsedSymbol(
                name=name,
                qualname=qualname,
                kind="method",
                start_line=start_line,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                signature=context.signature(node),
                visibility=_accessibility(node, name),
                parameters=_es_parameters(node.child_by_field_name("parameters"), context),
                parent_qualname=parent_qualname,
                parent_index=parent_index,
            )
        )
        if body is not None:
            self._visit_container(
                body,
                context,
                symbols,
                [],
                [],
                parent_index=index,
                parent_qualname=qualname,
                parent_kind="function",
                exported=False,
                in_function=True,
            )

    def _add_field(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int,
        parent_qualname: str,
        kind: str = "variable",
    ) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = context.text(name_node)
        start_line, start_col, end_line, end_col = context.span(node)
        symbols.append(
            ParsedSymbol(
                name=name,
                qualname=f"{parent_qualname}.{name}",
                kind=kind,
                start_line=start_line,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                signature=context.signature(node),
                visibility=_accessibility(node, name),
                parent_qualname=parent_qualname,
                parent_index=parent_index,
            )
        )

    def _add_variables(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        exported: bool,
        in_function: bool,
    ) -> None:
        for declarator in node.named_children:
            if declarator.type != "variable_declarator":
                continue
            name_node = declarator.child_by_field_name("name")
            value_node = declarator.child_by_field_name("value")
            if name_node is None:
                continue
            name = context.text(name_node)
            qualname = f"{parent_qualname}.{name}" if parent_qualname else name
            start_line, start_col, end_line, end_col = context.span(declarator)

            is_function = value_node is not None and value_node.type in _FUNCTION_VALUES
            if not is_function and in_function:
                continue

            parameters = ()
            if is_function and value_node is not None:
                parameters = _es_parameters(
                    value_node.child_by_field_name("parameters"), context
                )

            symbols.append(
                ParsedSymbol(
                    name=name,
                    qualname=qualname,
                    kind="function" if is_function else "variable",
                    start_line=start_line,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    signature=context.signature(declarator),
                    is_exported=exported,
                    visibility=_accessibility(declarator, name),
                    parameters=parameters,
                    parent_qualname=parent_qualname,
                    parent_index=parent_index,
                )
            )

    # ------------------------------------------------------------------- calls

    def _collect_calls(
        self, root, context: SourceContext, symbols: list[ParsedSymbol]
    ) -> list[ParsedCall]:
        """Attribute each call_expression/new_expression to its nearest symbol.

        Function declarations, class methods and variable-held arrows/functions
        are mapped back to their extracted symbol by source line and name. An
        anonymous callback or object-literal method has no extracted symbol, so
        its subtree is deliberately left unattributed instead of blaming the
        surrounding function.
        """
        by_location: dict[tuple[int, str], int] = {}
        for index, symbol in enumerate(symbols):
            by_location[(symbol.start_line, symbol.name)] = index

        calls: list[ParsedCall] = []
        mapped_values: set[tuple[int, int]] = set()
        boundary_types = {
            "class_declaration",
            "abstract_class_declaration",
            "object",
        }

        def symbol_for(node, name_node) -> int | None:
            if name_node is None:
                return None
            return by_location.get((context.position(node.start_byte)[0], context.text(name_node)))

        def visit(node, caller_index: int | None) -> None:
            mapped: int | None = None
            if node.type in {
                "function_declaration",
                "generator_function_declaration",
                "method_definition",
            }:
                mapped = symbol_for(node, node.child_by_field_name("name"))
            elif node.type == "variable_declarator":
                value = node.child_by_field_name("value")
                if value is not None and value.type in _FUNCTION_VALUES:
                    mapped = symbol_for(node, node.child_by_field_name("name"))
                    if mapped is not None:
                        mapped_values.add((value.start_byte, value.end_byte))
            elif node.type in _FUNCTION_VALUES:
                # Anonymous arrow/function expression not represented by a
                # symbol: do not attribute its calls to the outer function.
                if (node.start_byte, node.end_byte) not in mapped_values:
                    caller_index = None

            if mapped is not None:
                caller_index = mapped
            elif node.type in boundary_types:
                caller_index = None

            if node.type in {"call_expression", "new_expression"} and caller_index is not None:
                call = self._call_site(node, context, caller_index)
                if call is not None:
                    if (
                        call.qualifier is None
                        and call.callee_name in symbols[caller_index].parameters
                    ):
                        call.call_type = "shadowed"
                    calls.append(call)

            for child in node.named_children:
                visit(child, caller_index)

        visit(root, None)
        return calls

    def _call_site(
        self, node, context: SourceContext, caller_index: int
    ) -> ParsedCall | None:
        if node.type == "new_expression":
            callee = node.child_by_field_name("constructor")
            call_type = "constructor"
        else:
            callee = node.child_by_field_name("function")
            call_type = "call"
        if callee is None:
            return None
        line, col = context.position(node.start_byte)

        if callee.type == "identifier":
            name = context.text(callee)
            return ParsedCall(
                callee_name=name,
                callee_text=name,
                qualifier=None,
                call_type=call_type,
                line=line,
                col=col,
                caller_index=caller_index,
            )

        if callee.type == "member_expression":
            prop = callee.child_by_field_name("property")
            obj = callee.child_by_field_name("object")
            if prop is None:
                return None
            name = context.text(prop)
            qualifier = context.text(obj) if obj is not None else None
            if qualifier is not None and len(qualifier) > MAX_CALL_TEXT_CHARS:
                qualifier = qualifier[:MAX_CALL_TEXT_CHARS]
            text = f"{qualifier}.{name}" if qualifier else name
            return ParsedCall(
                callee_name=name,
                callee_text=text[:MAX_CALL_TEXT_CHARS],
                qualifier=qualifier,
                call_type="method" if call_type == "call" else "constructor",
                line=line,
                col=col,
                caller_index=caller_index,
            )

        text = context.text(callee)[:MAX_CALL_TEXT_CHARS]
        return ParsedCall(
            callee_name=text,
            callee_text=text,
            qualifier=None,
            call_type="dynamic",
            line=line,
            col=col,
            caller_index=caller_index,
        )

    # ----------------------------------------------------------------- imports

    def _import_statement(
        self, node, context: SourceContext, imports: list[ParsedImport]
    ) -> None:
        source_node = node.child_by_field_name("source")
        if source_node is None:
            return
        module = string_value(source_node, context)
        line, col = context.position(node.start_byte)
        statement_type_only = _is_type_token(node)

        clause = next(
            (child for child in node.named_children if child.type == "import_clause"), None
        )
        if clause is None:
            imports.append(
                ParsedImport(
                    module=module,
                    imported_name=None,
                    alias=None,
                    import_type="side_effect",
                    is_type_only=False,
                    line=line,
                    col=col,
                )
            )
            return

        for child in clause.named_children:
            if child.type == "identifier":
                imports.append(
                    ParsedImport(
                        module=module,
                        imported_name="default",
                        alias=context.text(child),
                        import_type="default",
                        is_type_only=statement_type_only,
                        line=line,
                        col=col,
                    )
                )
            elif child.type == "namespace_import":
                alias = next(
                    (c for c in child.named_children if c.type == "identifier"), None
                )
                imports.append(
                    ParsedImport(
                        module=module,
                        imported_name="*",
                        alias=context.text(alias) if alias is not None else None,
                        import_type="namespace",
                        is_type_only=statement_type_only,
                        line=line,
                        col=col,
                    )
                )
            elif child.type == "named_imports":
                for specifier in child.named_children:
                    if specifier.type != "import_specifier":
                        continue
                    name_node = specifier.child_by_field_name("name")
                    alias_node = specifier.child_by_field_name("alias")
                    imports.append(
                        ParsedImport(
                            module=module,
                            imported_name=context.text(name_node) if name_node else None,
                            alias=context.text(alias_node) if alias_node else None,
                            import_type="named",
                            is_type_only=statement_type_only or _is_type_token(specifier),
                            line=line,
                            col=col,
                        )
                    )

    def _export_statement(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        imports: list[ParsedImport],
        local_exports: list[str],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        parent_kind: str,
        in_function: bool,
    ) -> None:
        declaration = node.child_by_field_name("declaration")
        if declaration is not None:
            self._visit_container(
                _SingleChild(declaration),
                context,
                symbols,
                imports,
                local_exports,
                parent_index=parent_index,
                parent_qualname=parent_qualname,
                parent_kind=parent_kind,
                exported=True,
                in_function=in_function,
            )
            return

        source_node = node.child_by_field_name("source")
        clause = next(
            (child for child in node.named_children if child.type == "export_clause"), None
        )

        if source_node is None:
            if clause is not None:
                for specifier in clause.named_children:
                    if specifier.type != "export_specifier":
                        continue
                    name_node = specifier.child_by_field_name("name")
                    if name_node is not None:
                        local_exports.append(context.text(name_node))
            return

        module = string_value(source_node, context)
        line, col = context.position(node.start_byte)
        type_only = _is_type_token(node)

        if clause is not None:
            for specifier in clause.named_children:
                if specifier.type != "export_specifier":
                    continue
                name_node = specifier.child_by_field_name("name")
                alias_node = specifier.child_by_field_name("alias")
                imports.append(
                    ParsedImport(
                        module=module,
                        imported_name=context.text(name_node) if name_node else None,
                        alias=context.text(alias_node) if alias_node else None,
                        import_type="re_export",
                        is_type_only=type_only or _is_type_token(specifier),
                        line=line,
                        col=col,
                        kind="re_exports",
                    )
                )
        else:
            imports.append(
                ParsedImport(
                    module=module,
                    imported_name="*",
                    alias=None,
                    import_type="star",
                    is_type_only=type_only,
                    line=line,
                    col=col,
                    kind="re_exports",
                )
            )


class JavaScriptAdapter(ECMAScriptAdapter):
    """Concrete adapter registered for .js/.jsx/.mjs/.cjs files."""

    language = "javascript"
    extensions = (".js", ".jsx", ".mjs", ".cjs")
    grammar = "javascript"


class _SingleChild:
    """Adapter so an export declaration can reuse the normal dispatcher."""

    def __init__(self, child) -> None:
        self.named_children = [child]
