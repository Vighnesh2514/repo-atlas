"""JavaScript adapter tests using real source fixtures."""

from __future__ import annotations

from pathlib import Path

from app.parsers.engine import parse_source

FIXTURES = Path(__file__).parent / "fixtures" / "phase3"


def parse_fixture(name: str, language: str = "javascript"):
    return parse_source(language, (FIXTURES / name).read_bytes())


def by_qualname(result):
    return {symbol.qualname: symbol for symbol in result.symbols}


def test_javascript_symbols_and_exports() -> None:
    result = parse_fixture("javascript_sample.js")
    symbols = by_qualname(result)

    assert result.error is None
    assert symbols["ANSWER"].kind == "variable"
    assert symbols["ANSWER"].is_exported is True
    assert symbols["main"].kind == "function"
    assert symbols["main"].is_exported is True
    assert symbols["main.nested"].kind == "function"
    assert symbols["main.nested"].is_exported is False
    assert symbols["arrow"].kind == "function"
    assert symbols["arrow"].is_exported is False
    assert symbols["Widget"].kind == "class"
    assert symbols["Widget"].is_exported is True
    assert symbols["Widget.create"].kind == "method"
    assert symbols["Widget.render"].kind == "method"


def test_javascript_parameters_and_private_methods() -> None:
    result = parse_fixture("javascript_sample.js")
    symbols = by_qualname(result)

    assert symbols["main"].parameters == ("a", "b", "...rest")
    assert symbols["arrow"].parameters == ("value",)
    assert symbols["Widget.#secret"].visibility == "private"
    assert symbols["Widget.render"].parameters == ("data",)


def test_javascript_source_locations() -> None:
    result = parse_fixture("javascript_sample.js")
    symbols = by_qualname(result)

    assert symbols["main"].start_line == 10
    assert symbols["main"].end_line == 15
    assert symbols["Widget"].start_line == 19
    assert symbols["Widget.#secret"].start_line == 23


def test_javascript_import_forms() -> None:
    result = parse_fixture("javascript_sample.js")
    imports = result.imports

    rows = {(item.module, item.imported_name, item.alias, item.import_type) for item in imports}
    assert ("react", "default", "React", "default") in rows
    assert ("react", "useState", "useS", "named") in rows
    assert ("react", "useEffect", None, "named") in rows
    assert ("node:path", "*", "path", "namespace") in rows
    assert ("./utils.js", "default", "helper", "default") in rows
    assert ("./styles.css", None, None, "side_effect") in rows

    re_exports = {(item.module, item.imported_name, item.alias, item.import_type) for item in imports if item.kind == "re_exports"}
    assert ("./shared", "shared", "renamed", "re_export") in re_exports
    assert ("./constants", "*", None, "star") in re_exports


def test_javascript_local_export_list_marks_symbols() -> None:
    source = b"function local() {}\nconst value = 1;\nexport { local, value };\n"
    result = parse_source("javascript", source)
    symbols = by_qualname(result)

    assert symbols["local"].is_exported is True
    assert symbols["value"].is_exported is True


def test_javascript_syntax_error_does_not_raise() -> None:
    result = parse_source("javascript", b"function broken( {\n")

    assert result.has_syntax_errors is True
    assert result.error is None


def test_duplicate_method_names_keep_distinct_qualnames() -> None:
    source = b"class A { run() {} }\nclass B { run() {} }\n"
    result = parse_source("javascript", source)
    qualnames = [symbol.qualname for symbol in result.symbols]

    assert qualnames.count("A.run") == 1
    assert qualnames.count("B.run") == 1
