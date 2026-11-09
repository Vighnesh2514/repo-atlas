"""TypeScript and TSX adapter tests."""

from __future__ import annotations

from pathlib import Path

from app.parsers.engine import parse_source

FIXTURES = Path(__file__).parent / "fixtures" / "phase3"


def parse_fixture(name: str, language: str):
    return parse_source(language, (FIXTURES / name).read_bytes())


def by_qualname(result):
    return {symbol.qualname: symbol for symbol in result.symbols}


def test_typescript_declarations() -> None:
    result = parse_fixture("typescript_sample.ts", "typescript")
    symbols = by_qualname(result)

    assert result.error is None
    assert symbols["Area"].kind == "interface"
    assert symbols["Area"].is_exported is True
    assert symbols["Area.compute"].kind == "method"
    assert symbols["Area.label"].kind == "variable"
    assert symbols["ID"].kind == "type_alias"
    assert symbols["Color"].kind == "enum"
    assert symbols["Base"].kind == "class"
    assert symbols["Base.value"].visibility == "protected"
    assert symbols["Circle"].kind == "class"
    assert symbols["Circle.count"].visibility == "private"
    assert symbols["Circle.load"].kind == "method"
    assert symbols["Util"].kind == "module"
    assert symbols["Util.noop"].kind == "function"


def test_typescript_type_only_imports() -> None:
    result = parse_fixture("typescript_sample.ts", "typescript")
    rows = {(item.module, item.imported_name, item.alias, item.is_type_only) for item in result.imports}

    assert ("./types", "Shape", None, True) in rows
    assert ("./bar", "Bar", "Baz", False) in rows
    assert ("./bar", "Qux", None, True) in rows
    assert ("./def", "default", "Def", False) in rows
    assert ("./def", "named", None, False) in rows


def test_typescript_parameters_and_locations() -> None:
    result = parse_fixture("typescript_sample.ts", "typescript")
    symbols = by_qualname(result)

    assert symbols["Circle.load"].parameters == ("id", "opts?")
    assert symbols["Circle"].start_line == 25
    assert symbols["Circle.load"].start_line == 33
    assert symbols["Area"].start_line == 5


def test_tsx_components() -> None:
    result = parse_fixture("tsx_sample.tsx", "tsx")
    symbols = by_qualname(result)

    assert result.error is None
    assert symbols["Wrapper"].kind == "function"
    assert symbols["Wrapper"].parameters == ("{ children }",)
    assert symbols["Badge"].kind == "class"
    assert symbols["Badge.render"].kind == "method"
    assert result.imports[0].is_type_only is True


def test_typescript_syntax_error_is_partial() -> None:
    result = parse_fixture("broken.ts", "typescript")

    assert result.has_syntax_errors is True
    assert result.error is None


def test_typescript_overload_signatures_do_not_break_parsing() -> None:
    source = b"""
function f(a: string): string;
function f(a: number): number;
function f(a: any): any { return a; }
"""
    result = parse_source("typescript", source)

    assert result.error is None
    assert result.has_syntax_errors is False
    assert any(symbol.name == "f" for symbol in result.symbols)
