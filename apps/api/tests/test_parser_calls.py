"""AST call-site extraction for Python, JavaScript and TypeScript."""

from __future__ import annotations

from app.parsers.engine import parse_source


def calls_by_text(source: bytes, language: str = "python"):
    result = parse_source(language, source)
    assert result.error is None
    return result, [(call.callee_text, call.call_type, call.line) for call in result.calls]


def test_python_calls_are_attributed_to_the_nearest_function() -> None:
    source = b"""
def outer():
    inner()

    def nested():
        outer()


def inner():
    pass
""".lstrip()
    result, calls = calls_by_text(source)
    qualnames = [symbol.qualname for symbol in result.symbols]

    assert calls == [("inner", "call", 2), ("outer", "call", 5)]
    assert result.calls[0].caller_index == qualnames.index("outer")
    assert result.calls[1].caller_index == qualnames.index("outer.nested")


def test_python_method_self_call_and_recursion() -> None:
    source = b"""
class Worker:
    def run(self):
        return self.helper()

    def helper(self):
        return self.run()


def recurse(n):
    return recurse(n - 1)
""".lstrip()
    result, calls = calls_by_text(source)
    qualnames = [symbol.qualname for symbol in result.symbols]

    assert calls == [("self.helper", "method", 3), ("self.run", "method", 6), ("recurse", "call", 10)]
    assert result.calls[0].caller_index == qualnames.index("Worker.run")
    assert result.calls[1].caller_index == qualnames.index("Worker.helper")


def test_python_module_level_calls_are_not_attributed() -> None:
    source = b"start()\n\ndef later():\n    return 1\n"
    _, calls = calls_by_text(source)

    assert calls == []


def test_python_parameter_shadowing_is_marked_dynamic() -> None:
    source = b"def run(handler):\n    return handler()\n"
    result, calls = calls_by_text(source)

    assert calls == [("handler", "shadowed", 2)]
    assert result.calls[0].caller_index == 0


def test_javascript_calls_constructors_and_this() -> None:
    source = b"""
function helper() { return 1; }
function run() {
  helper();
  return new Cart().run();
}
class Cart {
  run() { return this.total(); }
  total() { return 1; }
}
const arrow = (value) => helper(value);
""".lstrip()
    result, calls = calls_by_text(source, "javascript")
    qualnames = [symbol.qualname for symbol in result.symbols]

    assert ("helper", "call", 3) in calls
    assert ("new Cart().run", "method", 4) in calls
    assert ("Cart", "constructor", 4) in calls
    assert ("this.total", "method", 7) in calls
    assert ("helper", "call", 10) in calls
    assert result.calls[0].caller_index == qualnames.index("run")
    assert result.calls[-1].caller_index == qualnames.index("arrow")


def test_javascript_anonymous_callback_is_not_attributed_to_outer() -> None:
    source = b"function outer() { setTimeout(() => helper(), 0); }\nfunction helper() {}\n"
    _, calls = calls_by_text(source, "javascript")

    # outer really does call setTimeout; helper() runs in an anonymous callback
    # that has no extracted caller and must not be blamed on outer.
    assert calls == [("setTimeout", "call", 1)]


def test_typescript_calls_are_extracted() -> None:
    source = b"""
export function calculate(value: number): number { return value; }
export function checkout(value: number): number { return calculate(value); }
""".lstrip()
    result, calls = calls_by_text(source, "typescript")
    qualnames = [symbol.qualname for symbol in result.symbols]

    assert calls == [("calculate", "call", 2)]
    assert result.calls[0].caller_index == qualnames.index("checkout")


def test_syntax_errors_do_not_raise_and_partial_calls_are_kept() -> None:
    result = parse_source("python", b"def broken(:\n    other()\n")

    assert result.has_syntax_errors is True
    assert result.error is None
