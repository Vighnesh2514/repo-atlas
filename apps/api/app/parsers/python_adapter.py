"""Python extraction via Tree-sitter."""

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
        function_nodes: dict[tuple[int, int], int] = {}

        self._collect_imports(tree.root_node, context, imports)
        self._visit_children(
            tree.root_node,
            context,
            symbols,
            parent_index=None,
            parent_qualname=None,
            parent_kind="module",
            in_function=False,
            function_nodes=function_nodes,
        )
        calls = self._collect_calls(tree.root_node, context, symbols, function_nodes)

        return ParseResult(
            language=self.language,
            symbols=symbols,
            imports=imports,
            calls=calls,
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
        function_nodes: dict[tuple[int, int], int],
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
                    function_nodes=function_nodes,
                )
            elif node.type == "class_definition":
                self._add_class(
                    node,
                    context,
                    symbols,
                    parent_index=parent_index,
                    parent_qualname=parent_qualname,
                    function_nodes=function_nodes,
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
        function_nodes: dict[tuple[int, int], int],
    ) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = context.text(name_node)
        qualname = f"{parent_qualname}.{name}" if parent_qualname else name
        body = node.child_by_field_name("body")
        start_line, start_col, end_line, end_col = context.span(node)

        index = len(symbols)
        function_nodes[(node.start_byte, node.end_byte)] = index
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
                function_nodes=function_nodes,
            )

    def _add_class(
        self,
        node,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        *,
        parent_index: int | None,
        parent_qualname: str | None,
        function_nodes: dict[tuple[int, int], int],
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
                function_nodes=function_nodes,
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

    # -------------------------------------------------------------------- calls

    def _collect_calls(
        self,
        root,
        context: SourceContext,
        symbols: list[ParsedSymbol],
        function_nodes: dict[tuple[int, int], int],
    ) -> list[ParsedCall]:
        """Walk the whole AST and attribute each call to its nearest function.

        A separate walker avoids changing symbol traversal and correctly handles
        calls nested in expressions, arguments, comprehensions and nested
        functions. Calls in class bodies or at module level have no function
        caller and are intentionally skipped.
        """
        calls: list[ParsedCall] = []

        def visit(node, caller_index: int | None) -> None:
            mapped = function_nodes.get((node.start_byte, node.end_byte))
            if mapped is not None:
                caller_index = mapped
            if node.type == "call" and caller_index is not None:
                call = self._call_site(node, context, caller_index)
                if call is not None:
                    if (
                        call.qualifier is None
                        and call.callee_name in symbols[caller_index].parameters
                    ):
                        # A parameter shadows any imported/same-file function
                        # with the same spelling; the call target is dynamic.
                        call.call_type = "shadowed"
                    calls.append(call)
            for child in node.named_children:
                visit(child, caller_index)

        visit(root, None)
        return calls

    def _call_site(
        self, node, context: SourceContext, caller_index: int
    ) -> ParsedCall | None:
        function = node.child_by_field_name("function")
        if function is None:
            return None
        line, col = context.position(node.start_byte)
        if function.type == "identifier":
            name = context.text(function)
            return ParsedCall(
                callee_name=name,
                callee_text=name,
                qualifier=None,
                call_type="call",
                line=line,
                col=col,
                caller_index=caller_index,
            )
        if function.type == "attribute":
            attribute = function.child_by_field_name("attribute")
            obj = function.child_by_field_name("object")
            if attribute is None:
                return None
            name = context.text(attribute)
            qualifier = context.text(obj) if obj is not None else None
            if qualifier is not None and len(qualifier) > MAX_CALL_TEXT_CHARS:
                qualifier = qualifier[:MAX_CALL_TEXT_CHARS]
            text = f"{qualifier}.{name}" if qualifier else name
            return ParsedCall(
                callee_name=name,
                callee_text=text[:MAX_CALL_TEXT_CHARS],
                qualifier=qualifier,
                call_type="method",
                line=line,
                col=col,
                caller_index=caller_index,
            )

        text = context.text(function)[:MAX_CALL_TEXT_CHARS]
        return ParsedCall(
            callee_name=text,
            callee_text=text,
            qualifier=None,
            call_type="dynamic",
            line=line,
            col=col,
            caller_index=caller_index,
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
