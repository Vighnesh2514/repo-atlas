"""Python adapter tests using real source fixtures."""

from __future__ import annotations

from pathlib import Path

from app.parsers.engine import parse_source

FIXTURES = Path(__file__).parent / "fixtures" / "phase3"


def parse_fixture(name: str, language: str = "python"):
    return parse_source(language, (FIXTURES / name).read_bytes())


def by_qualname(result):
    return {symbol.qualname: symbol for symbol in result.symbols}


def test_python_symbols_kinds_and_nesting() -> None:
    result = parse_fixture("python_sample.py")
    symbols = by_qualname(result)

    assert result.error is None
    assert result.has_syntax_errors is False
    assert symbols["MAX_RETRIES"].kind == "variable"
    assert symbols["outer"].kind == "function"
    assert symbols["outer.inner"].kind == "function"
    assert symbols["Repository"].kind == "class"
    assert symbols["Repository.find"].kind == "method"
    assert symbols["Repository"].parent_index is None
    assert symbols["Repository.find"].parent_index == result.symbols.index(symbols["Repository"])

    outer_index = result.symbols.index(symbols["outer"])
    assert symbols["outer.inner"].parent_index == outer_index


def test_python_source_locations_and_docs() -> None:
    result = parse_fixture("python_sample.py")
    symbols = by_qualname(result)

    assert (symbols["Repository"].start_line, symbols["Repository"].end_line) == (20, 33)
    assert (symbols["outer"].start_line, symbols["outer"].end_line) == (11, 17)
    assert symbols["outer"].start_col == 1
    assert symbols["Repository"].doc == "Repository handler."
    assert symbols["outer"].doc == "Outer function."


def test_python_parameters_and_visibility() -> None:
    result = parse_fixture("python_sample.py")
    symbols = by_qualname(result)

    assert symbols["outer"].parameters == ("value", "*args", "**kwargs")
    assert symbols["Repository.find"].parameters == ("self", "query", "limit")
    assert symbols["Repository.__init__"].visibility == "public"
    assert symbols["Repository.find"].visibility == "public"


def test_python_private_and_protected_names() -> None:
    source = b'''
class Example:
    def _protected(self):
        pass

    def __private(self):
        pass
'''
    result = parse_source("python", source)
    symbols = by_qualname(result)

    assert symbols["Example._protected"].visibility == "protected"
    assert symbols["Example.__private"].visibility == "private"


def test_python_imports() -> None:
    result = parse_fixture("python_sample.py")
    imports = result.imports

    assert len(imports) == 4
    modules = {(item.module, item.imported_name, item.alias, item.import_type) for item in imports}
    assert ("os", None, None, "module") in modules
    assert ("typing", "List", None, "named") in modules
    assert (".models", "User", None, "relative") in modules
    assert ("app.services", "users", "user_service", "named") in modules
    assert all(item.line >= 3 for item in imports)


def test_python_syntax_error_is_partial_not_fatal() -> None:
    result = parse_source("python", b"def broken(:\n    pass\n")

    assert result.has_syntax_errors is True
    assert result.error is None


def test_python_empty_file() -> None:
    result = parse_fixture("empty.py")

    assert result.error is None
    assert result.has_syntax_errors is False
    assert result.symbols == []
    assert result.imports == []


def test_unsupported_language_is_reported() -> None:
    result = parse_source("ruby", b"def hello; end\n")

    assert result.error is not None
    assert "Unsupported" in result.error
    assert result.symbols == []
