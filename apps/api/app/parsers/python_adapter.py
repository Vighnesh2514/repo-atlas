"""Python extraction via Tree-sitter."""

from __future__ import annotations

from app.parsers.base import (
    MAX_PARAMETERS,
    ParseResult,
    ParsedImport,
    ParsedSymbol,
    SourceAdapter,
    SourceContext,
    clamp_parameters,
    docstring_from_block,
)
from app.parsers.tree_sitter_cache import parser_for


def _visibility(name: str) -> str:
    if name.startswith("__") and name.endswith("__"):
        return "public"  # dunder protocol methods are public by convention
    if name.startswith("__"):
        return "private"
    if name.startswith("_"):
        return "protected"
    return "public"


def _first_identifier(node) -> str | None:
    for child in node.named_children:
        if child.type == "identifier":
            return child.text.decode("utf-8", "replace")
    return None


def _parameter_names(parameters, context: SourceContext) -> tuple[str, ...]:
    if parameters is None:
        return ()
    values: list[str] = []
    for child in parameters.named_children:
        if child.type == "identifier":
            values.append(context.text(child))
        elif child.type == "typed_parameter":
            name = _first_identifier(child)
            if name:
                values.append(name)
        elif child.type in {"default_parameter", "typed_default_parameter"}:
            name_node = child.child_by_field_name("name")
            if name_node is not None:
                values.append(context.text(name_node))
        elif child.type == "list_splat_pattern":
            name = _first_identifier(child)
            if name:
                values.append(f"*{name}")
        elif child.type == "dictionary_splat_pattern":
            name = _first_identifier(child)
            if name:
                values.append(f"**{name}")
        if len(values) >= MAX_PARAMETERS:
            break
    return clamp_parameters(values)


class PythonAdapter(SourceAdapter):
    language = "python"
    extensions = (".py", ".pyi")

    def parse(self, source: bytes) -> ParseResult:
        tree = parser_for("python").parse(source)
        context = SourceContext(source)
        symbols: list[ParsedSymbol] = []
        imports: list[ParsedImport] = []

        self._collect_imports(tree.root_node, context, imports)
        self._visit_children(
            tree.root_node,
            context,
            symbols,
            parent_index=None,
            parent_qualname=None,
            parent_kind="module",
            in_function=False,
        )

        return ParseResult(
            language=self.language,
            symbols=symbols,
            imports=imports,
            has_syntax_errors=bool(tree.root_node.has_error),
        )

    # ------------------------------------------------------------------ symbols

    def _visit_children(
        self,
        container,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        parent_kind: str,
        in_function: bool,
    ) -> None:
        for child in container.named_children:
            node = child
            if child.type == "decorated_definition":
                definition = child.child_by_field_name("definition")
                if definition is None:
                    continue
                node = definition

            if node.type == "function_definition":
                self._add_function(
                    node,
                    context,
                    symbols,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                    parent_kind=parent_kind,
                )
            elif node.type == "class_definition":
                self._add_class(
                    node,
                    context,
                    symbols,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                )
            elif node.type == "assignment" and not in_function:
                self._add_variable(
                    node,
                    context,
                    symbols,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                )

    def _add_function(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        parent_kind: str,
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
                visibility=_visibility(name),
                doc=docstring_from_block(body, context),
                parameters=_parameter_names(node.child_by_field_name("parameters"), context),
                parent_qualname=parent_qualname,
                parent_index=parent_index,
            )
        )

        if body is not None:
            self._visit_children(
                body,
                context,
                symbols,
                parent_index=index,
                parent_qualname=qualname,
                parent_kind="function",
                in_function=True,
            )

    def _add_class(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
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
                visibility=_visibility(name),
                doc=docstring_from_block(body, context),
                parent_qualname=parent_qualname,
                parent_index=parent_index,
            )
        )

        if body is not None:
            self._visit_children(
                body,
                context,
                symbols,
                parent_index=index,
                parent_qualname=qualname,
                parent_kind="class",
                in_function=False,
            )

    def _add_variable(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
    ) -> None:
        left = node.child_by_field_name("left")
        if left is None or left.type != "identifier":
            return
        name = context.text(left)
        qualname = f"{parent_qualname}.{name}" if parent_qualname else name
        start_line, start_col, end_line, end_col = context.span(node)
        symbols.append(
            ParsedSymbol(
                name=name,
                qualname=qualname,
                kind="variable",
                start_line=start_line,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                signature=context.signature(node),
                visibility=_visibility(name),
                parent_qualname=parent_qualname,
                parent_index=parent_index,
            )
        )

    # ------------------------------------------------------------------ imports

    def _collect_imports(
        self, node, context: SourceContext, imports: list[ParsedImport]
    ) -> None:
        for child in node.named_children:
            if child.type == "import_statement":
                self._import_statement(child, context, imports)
            elif child.type == "import_from_statement":
                self._import_from(child, context, imports)
            else:
                self._collect_imports(child, context, imports)

    def _import_statement(
        self, node, context: SourceContext, imports: list[ParsedImport]
    ) -> None:
        line, col = context.position(node.start_byte)
        for name_node in node.children_by_field_name("name"):
            if name_node.type == "dotted_name":
                imports.append(
                    ParsedImport(
                        module=context.text(name_node),
                        imported_name=None,
                        alias=None,
                        import_type="module",
                        is_type_only=False,
                        line=line,
                        col=col,
                    )
                )
            elif name_node.type == "aliased_import":
                module_node = name_node.child_by_field_name("name")
                alias_node = name_node.child_by_field_name("alias")
                imports.append(
                    ParsedImport(
                        module=context.text(module_node) if module_node is not None else "",
                        imported_name=None,
                        alias=context.text(alias_node) if alias_node is not None else None,
                        import_type="module",
                        is_type_only=False,
                        line=line,
                        col=col,
                    )
                )

    def _import_from(
        self, node, context: SourceContext, imports: list[ParsedImport]
    ) -> None:
        module_node = node.child_by_field_name("module_name")
        module = context.text(module_node) if module_node is not None else ""
        line, col = context.position(node.start_byte)
        is_relative = module.startswith(".")

        wildcard = any(child.type == "wildcard_import" for child in node.children)
        if wildcard:
            imports.append(
                ParsedImport(
                    module=module,
                    imported_name="*",
                    alias=None,
                    import_type="star",
                    is_type_only=False,
                    line=line,
                    col=col,
                )
            )
            return

        names = node.children_by_field_name("name")
        if not names:
            imports.append(
                ParsedImport(
                    module=module,
                    imported_name=None,
                    alias=None,
                    import_type="relative" if is_relative else "named",
                    is_type_only=False,
                    line=line,
                    col=col,
                )
            )
            return

        for name_node in names:
            if name_node.type == "aliased_import":
                original = name_node.child_by_field_name("name")
                alias_node = name_node.child_by_field_name("alias")
                imports.append(
                    ParsedImport(
                        module=module,
                        imported_name=context.text(original) if original is not None else None,
                        alias=context.text(alias_node) if alias_node is not None else None,
                        import_type="relative" if is_relative else "named",
                        is_type_only=False,
                        line=line,
                        col=col,
                    )
                )
            else:
                imports.append(
                    ParsedImport(
                        module=module,
                        imported_name=context.text(name_node),
                        alias=None,
                        import_type="relative" if is_relative else "named",
                        is_type_only=False,
                        line=line,
                        col=col,
                    )
                )
